# Event types (Step 2 catalogue)

The contract every summary template is written against. EventRecord stays **schema_version 1**;
Step 2 adds event types only. The frontend writes the templates in `contracts/summaries.py`
from this page; the backend keeps this page and the engine in sync (a test renders every event
of a 50-year world and fails on a `?` or a `kind #id` in the text).

## Rules

- **Actors.** Every event about a member of a house lists that house as an actor with role
  `house` (and the other party's house as `spouse_house`, `previous_house`, `regent_house`,
  `mother_house`, `father_house`, `parent_house`, `granter_house`, `target_house` where there is
  one). The per-house feed and the chronicle are `events(actor=EntityRef(kind="house", id=h))`,
  so this is what puts an event in a house's history. Lowborn characters have no house, so
  their house actor is simply absent.
- **Roles are placeholder names.** `render_summary` puts every actor's display name under its
  role, so a template for `character.married` can say `{character} married {spouse}`.
- **Summary params carry every non-entity value a template needs** (age, cause, reason ...).
  Entities are never in params; they come from actors and `place`.
- **Summary keys.** `summary.key` is the event type except where the table says
  "key variants": the engine then emits `<type>.<variant>` (for example `title.passed.inheritance`)
  so the matching template wins. Give the plain type a template too (fallback).
- **Names in details only on creation events** (`character.appeared`, `character.born`,
  `house.founded`, `house.raised`, `title.created`, `realm.founded`); everything else holds ids.
- **Enum-like values are open strings.** Lists below are what Step 2 emits; give each a
  `VALUE_TEXT` entry. Unknown values must render as-is.
- **Display names** (the api name lookup; also `names` in every view): character = given name
  plus house name (`Aldric Varreth`), or the given name alone for the lowborn or houseless;
  house = `House Varreth` (`HouseView.name` is `Varreth`); title and realm = the title's name
  (`March of Varreth`, `Crown of Veialol`); province = its name; species = its table name.
- `place` is a province (the seat involved) or null.
- **"Living" means alive and in court.** A character who left court is no longer simulated: never
  dies, never marries, does not count as a house member (extinction, head, `living_members`) and
  cannot inherit. Their history stays in the log.

Kinds used: `character`, `house`, `title`, `realm`, `province`.

## Ids

Characters, houses and titles are separate id spaces, contiguous from 0 in creation order.
Title ids: holds = province ids 0..P-1, then marches, then Crowns. **Realm ids are the Step 1
ids** (0..R-1, one per founded Crown); `RealmView.title` is the Crown's title id and
`TitleView.realm` is a realm id. `WorldInfo.realm_count` counts independent rulers, so one
ruler holding two Crowns is one realm there (while `state.realms` still lists both Crowns).
`province.owner` is the realm id at the top of the hold's liege chain.

## Changed in Step 2

### `realm.founded` (genesis)
- actors: `realm` (kind realm) `subject`; place: capital province.
- details: `realm`, `title` (the Crown's title id), `name`, `tier` ("crown"), `capital`, `provinces`
- params: none. Template `{realm} was founded, seated at {place}.` still fits.
- Harvest and development events keep `realm: owner`.

## New event types

`Systems` lists who may emit the type (the first is the owner). Key variants are `summary.key`s.

| Type | Systems | Actors (kind: role) | Place | details | summary params | Key variants |
|---|---|---|---|---|---|---|
| `character.appeared` | genesis, court, succession | character: `character`; house: `house` | house seat | `character, name, sex, birth_turn, culture, house, origin, species, essence, aptitudes, traits, base_fertility, health` | `age`, `origin`, `species` | none |
| `character.born` | family | character: `child`, `mother`, `father`; house: `house`, `mother_house`, `father_house` (the last two only if different from `house`) | child's house seat | `character, name, sex, mother, father, house, culture, species, essence, aptitudes, traits, base_fertility, health` | `sex`, `species` | none |
| `character.married` | genesis, court | character: `character`, `spouse`; house: `house`, `spouse_house` | seat of `character`'s house (or `spouse`'s) | `character, spouse` | `age`, `spouse_age` | none |
| `character.fell_ill` | health | character: `character`; house: `house` | house seat | `character, illness, severity, health, ends_turn, fatal` | `illness`, `severity` | none |
| `character.recovered` | health | character: `character`; house: `house` | house seat | `character, illness, health` | `illness` | none |
| `character.died` | health, family | character: `character`; house: `house`, `spouse_house` (the spouse's house, if different) | house seat | `character, cause, age` | `cause`, `age` | none |
| `character.left_court` | court | character: `character`; house: `house` | house seat | `character, age` | `age` | none |
| `house.founded` | genesis, succession, court | house: `house`; character: `founder`; house: `parent_house` (offshoots) | seat | `house, name, founder, parent_house, seat, origin, members` | `origin` | `house.founded.<origin>` (`genesis`, `offshoot`) |
| `house.raised` | court, succession | house: `house`; character: `founder`; character: `granter` and house: `granter_house` (only when a liege raises him; a Crown with no liege has none) | seat | `house, name, founder, seat, title, granter` | none | none |
| `house.line_moved` | succession | house: `house`, `previous_house` (one per old house); character: `character` (the heiress) | house seat | `house, character, members, from` | `count` | none |
| `house.extinct` | health, family, court, succession | house: `house`; character: `last_member`; house: `into_house` (`line_moved` only) | house seat | `house, last_member, how` (+ `into` for `line_moved`) | `how` | `house.extinct.left_court`, `house.extinct.line_moved` (the last members moved into another house; plain key = died) |
| `title.created` | genesis | title: `title` | seat province | `title, tier, name, de_jure_liege, law, province, realm, holds` | `tier` | none |
| `title.passed` | genesis, succession, court | title: `title`; character: `heir`, `previous`; character: `granter` (reason `grant`: the same person as `previous`); house: `house` (heir's), `previous_house` | title seat | `title, from, to, reason, law` | `reason`, `law` | `title.passed.<reason>` |
| `title.liege_changed` | succession, court | title: `title`, `liege`; character: `holder`; house: `house` | title seat | `title, liege, previous` | none | none |
| `regency.began` | succession | character: `ward`, `regent`; house: `house` (ward's), `regent_house` | ward's seat | `ward, regent, titles` | `age` (ward's) | none |
| `regency.ended` | succession | character: `ward`, `regent`; house: `house`, `regent_house` | ward's seat | `ward, regent, reason` | `reason` | none |
| `claim.gained` | succession | character: `claimant`; title: `title`; house: `house` | title seat | `claimant, title, reason` | `reason` | none |
| `opinion.formed` | succession, court | character: `character`, `target`; house: `house`, `target_house` | null | `character, target, value, reason, half_life` | `reason`, `value` | `opinion.formed.<reason>` |
| `crowd.year_tallied` | crowd (bookkeeping) | none | null | `year, population, shocks, harvests` | `year`, `population` (total) | none |
| `province.unrest_rose` | crowd | character: `holder`; house: `house` | province | `level, unrest` | `level` | none |

`previous`, `previous_house`, `parent_house`, `regent_house`, `spouse_house`, `mother_house`,
`father_house`, `granter_house`, `target_house` and `house` are left out when there is no such
entity (genesis grants, lowborn spouses ...). `title.passed` with `reason` `genesis` has no
`previous`; `from` is then null.

`house.founded` for a genesis house lists the founder (a `character.appeared` follows it).
`members` (offshoots) are the founder and any unmarried children who move to the new house.

### Values

| Placeholder | Values |
|---|---|
| `origin` (character) | `genesis`, `lowborn_spouse`, `raised` |
| `origin` (house) | `genesis`, `offshoot` |
| `species` | `human`, `elder`, `hillfolk` (placeholders; the table is data, `names["species:<id>"]` is the display name) |
| `sex` | `female`, `male` |
| `cause` | `infancy`, `illness`, `old_age`, `childbirth`, `mishap` |
| `illness` | `fever`, `wasting`, `flux`, `cough` |
| `severity` | 2, 3 (ints) |
| `reason` (title.passed) | `genesis`, `inheritance`, `partition`, `escheat`, `grant`, `vassal_elevated` |
| `law` | `eldest`, `partition` |
| `reason` (regency.ended) | `came_of_age`, `ward_died`, `regent_died` |
| `reason` (claim.gained) | `passed_over`, `escheat_kin` |
| `reason` (opinion.formed) | `passed_over`, `granted`, `dispossessed` |
| `how` (house.extinct) | `died`, `left_court`, `line_moved` |
| `tier` | `hold`, `march`, `crown` |
| `level` | 0.5, 0.8 (floats) |

Suggested templates (the frontend owns the wording):

- `character.born`: `{child} was born to {mother} and {father}.`
- `character.died`: `{character} died {cause}, aged {age}.`
- `character.married`: `{character} married {spouse}.`
- `title.passed.inheritance`: `{heir} inherited {title} from {previous}.`
- `regency.began`: `{regent} became regent for {ward}, aged {age}.`

## Step 3a (economy) and 3b (war) catalogue

Additive: EventRecord stays **schema_version 1**. New entity kinds (valid in `actors` and
`place`, names in every view's `names` as `"war:3"`, `"army:7"`, `"loan:2"`): `war`, `army`,
`loan`; reserved for Steps 3c-3e: `scheme`, `faction`, `alliance`, `secret`.

**Parties.** A *party* is a Crown title id. A side of a war is every Crown one ruler holds (his
polity). `war.declared` lists the attacking Crown as `attacker` (title) and the defending Crown
as `defender` (title) plus both realms and both leaders; every later war event lists the `war`.
Realm ids are unchanged (`province.owner` stays the realm at the top of the liege chain).

**Bookkeeping.** `treasury.settled` (quarterly, per-character deltas `[id, tax, tribute, army,
court, interest, estate, balance_after]`) and `realm.year_tallied` (yearly; rows `[ruler,
[realms], provinces, population, gold, income, manpower, army]` and `marches` rows `[char, gold,
income]`) have no actors and are excluded from the chronicle, the share metrics and the
story-beat detectors. Every other money event is a story event.

| Type | Systems | Actors (kind: role) | Place | details | summary params | Key variants |
|---|---|---|---|---|---|---|
| `treasury.settled` | economy (bookkeeping) | none | null | `quarter, deltas` | `quarter` | none |
| `realm.year_tallied` | economy (bookkeeping) | none | null | `year, rulers, marches, provinces` | `year` | none |
| `building.completed` | economy | character: `holder`; house: `house`; realm: `realm` | the province | `builder, building, cost, province` | `building` | none |
| `loan.made` | economy | loan: `loan`; character: `lender`, `borrower`; house: `lender_house`, `borrower_house` | null | `loan, lender, borrower, principal, rate_bp` | `principal` | none |
| `loan.repaid` | economy | loan: `loan`; character: `lender`, `borrower`; house: `lender_house`, `borrower_house` | null | `loan, amount` | `amount` | none |
| `loan.defaulted` | economy | loan: `loan`; character: `lender`, `borrower`; house: `lender_house`, `borrower_house` | null | `loan, amount` | `amount` | none |
| `treasury.bankrupted` | economy | character: `ruler`; house: `house`; realm: `realm` | seat province | `character, gold, income` | `debt` | none |
| `treasury.inherited` | succession | character: `dead`, `heir`; house: `heir_house`, `house` | seat or null | `from, to, gold, loans, reason` | `gold`, `reason` | none |
| `treasury.transferred` | war | character: `payer`, `payee`; house: `payer_house`, `payee_house`; war: `war` | null | `from, to, amount, reason` | `amount`, `reason` | `treasury.transferred.<reason>` (`tribute`) |
| `province.famine` | crowd | character: `holder`; house: `house` | province | `population_before, population_after, cause` | `cause` | `province.famine.<cause>` (`harvest`, `war`) |
| `war.declared` | war | war: `war`; title: `attacker`, `defender`; realm: `attacker_realm`, `defender_realm`; character: `attacker_leader`, `defender_leader`; house: `attacker_house`, `defender_house` | first goal province | `war, name, kind, pretext, attackers, defenders, goal, score, why` | `kind`, `pretext`, `name` | `war.declared.<kind>` (`claim`, `debt`, `opportunism`) |
| `war.ended` | war | war: `war`; title: `attacker`, `defender`; realm: `attacker_realm`, `defender_realm`; character: `attacker_leader`, `defender_leader`; house: `attacker_house`, `defender_house` | null | `war, outcome, score, years, ceded, tribute, prisoners` | `outcome`, `years` | `war.ended.<outcome>` (`attacker_victory`, `defender_victory`, `white_peace`, `exhaustion`) |
| `army.raised` | military | army: `army`; war: `war`; realm: `realm`; character: `commander`, `owner`; house: `commander_house` | muster province | `army, war, party, owner, commander, strength, muster, sources` | `strength` | none |
| `army.marched` | military | army: `army`; war: `war`; realm: `realm`; character: `commander`; house: `commander_house` | departure province | `army, purpose, route` (`[[province, arrive_turn], ...]`) | `purpose` | none |
| `army.arrived` | military | army: `army`; war: `war`; realm: `realm`; character: `commander`; house: `commander_house` | the province | `army, province` | none | none |
| `army.commander_named` | military | army: `army`; war: `war`; realm: `realm`; character: `commander` (the old one), `new_commander`; house: `commander_house`, `new_commander_house` | the army's province | `army, commander, reason` | none | none |
| `army.disbanded` | military | army: `army`; war: `war`; realm: `realm`; character: `commander`; house: `commander_house` | the army's province | `army, war, reason, strength_left` | `reason` | `army.disbanded.<reason>` (`peace`, `destroyed`, `unpaid`, `no_war`) |
| `army.deserted` | military | army: `army`; war: `war`; realm: `realm`; character: `commander`; house: `commander_house` | the army's province | `army, lost, reason, strength_left` | `lost` | `army.deserted.<reason>` (`unpaid`) |
| `battle.fought` | military | army: `attacker_army`, `defender_army`; war: `war`; realm: `attacker_realm`, `defender_realm`; character: `attacker_commander`, `defender_commander`; house: `attacker_commander_house`, `defender_commander_house` | the province | `war, attacker_army, defender_army, province, strengths_before, losses, winner, retreat_to, terrain_mod, luck, fates` | `losses_attacker`, `losses_defender`, `winner` (army ref) | none |
| `siege.began` | military | army: `army`; war: `war`; realm: `realm`; character: `commander`; house: `commander_house`; realm: `defender_realm` | the province | `army, province, fort, garrison, ends_turn` | `fort`, `months` | none |
| `siege.fell` | military | army: `army`; war: `war`; realm: `realm`; character: `commander`; house: `commander_house`; realm: `defender_realm` | the province | `army, province, war` | none | none |
| `siege.lifted` | military | army: `army`; war: `war`; realm: `realm`; character: `commander`; house: `commander_house` | the province | `army, province, reason` | none | none |
| `province.liberated` | war | realm: `realm`; war: `war` | the province | `province, war` | none | none |
| `prisoner.taken` | military | character: `prisoner`, `captor`; house: `house`, `captor_house`; war: `war` | the province | `prisoner, captor, war, reason, captor_side` | `reason` | none |
| `prisoner.released` | war | character: `prisoner`; house: `house`; war: `war` | null | `prisoner, captor, war, reason` | `reason` | none |

Changed existing types (same shapes, new values):

- `title.passed` `reason` += `conquest` (a hold or Crown changes hands at peace; a Crown whose
  last province is ceded passes to the winner so no title is ever landless). Extra details:
  `war`, and `province` for a hold. Actors gain `war`.
- `title.liege_changed` and `claim.gained` carry the `war` actor when a war caused them;
  `claim.gained` `reason` += `conquered`.
- `opinion.formed` `reason` += `bankrupt`, `aggression`, `defaulted`.
- `province.development_changed` `reason` += `devastation`, `building`; a development change
  caused by a building cites its `building.completed` in `caused_by`.
- `character.died` `cause` += `battle` (emitted before the turn's succession, as ever).
- `house.extinct` and `character.died` may list a `war` actor when the death was in battle.

### Values (Step 3a/3b)

| Placeholder | Values |
|---|---|
| `building` | `granary`, `market`, `fort`, `barracks`, `shrine` |
| `kind` (war) | `claim`, `debt`, `opportunism` (3d adds `revolt`, `independence`, `succession`; 3c `alliance`) |
| `pretext` | `claim`, `debt`, `none` |
| `outcome` (war) | `attacker_victory`, `defender_victory`, `white_peace`, `exhaustion` |
| `reason` (treasury.transferred) | `tribute` (3c adds `dowry`, `gift`; ransom later) |
| `reason` (army.disbanded) | `peace`, `destroyed`, `unpaid`, `no_war` (the war ended another way) |
| `reason` (army.deserted) | `unpaid` |
| `purpose` (army.marched) | `attack`, `intercept` |
| `cause` (province.famine) | `harvest`, `war` |
| `reason` (treasury.inherited) | `inheritance`, `dissolved` (no heir; the estate pays its debts and the rest is lost) |
| `reason` (prisoner.*) | `battle`, `peace` |
| `reason` (army.commander_named) | `replacement` |
| `reason` (siege.lifted) | `no_longer_hostile` |

## Step 3c (alliances and marriage), 3d (instability), 3e (intrigue) catalogue

Additive again: EventRecord stays **schema_version 1**. New entity kinds (valid in `actors`, with
names in every view's `names` as `"alliance:3"`, `"faction:2"`, `"crisis:1"`, `"uprising:4"`,
`"scheme:5"`, `"secret:6"`): `alliance`, `faction`, `crisis`, `uprising`, `scheme`, `secret`.

**Alliances** are keyed to Crown titles (`a`, `b`) and need a dynastic marriage: a spouse is a
ruler or a ruler's child. They end on the death of every linking spouse (`death`), when the two
sides are put on opposite sides of a war (`war_between`), or by betrayal (`alliance.broken`, a
declaration against an ally). An ally is *called* into a war, answers once (`war.joined` or
`war.call_refused`), and then fights as a party: its Crown is appended to the war side and it
raises its own armies. At most 4 parties a side.

**Instability.** A *faction* presses a Crown or March title: `independence` (a vassal's march
faction that can end in a war of kind `independence`, a conceded gift, or a crushed faction) or
`claimant` (resolved without war by a roll recorded in `faction.formed`: `success`, `due_turn`).
A *crisis* is the claimant matter around a succession; an *uprising* is a peasant rising in one
province with its outcome (`success`, `ends_turn`) recorded when it begins. A successful
independence victory creates a new realm in the same turn: `realm.founded` (reason
`independence`), `title.created`, `title.passed` (`independence`), `title.liege_changed` per
march, all caused by the faction and the war.

**Intrigue.** `scheme.started` is **secret** (`visibility: secret`) and records everything the
roll decided: `success`, `ends_turn`, `discovery_turn`, `known_by`. Chronicle, house pages and
feeds hide secret events; a secret becomes public knowledge only through `scheme.discovered`
(public). A murder is an ordinary public `character.died` whose `cause` is the *apparent* cause
(`illness`, `mishap`, `old_age`) with no `caused_by`; the secret `scheme.succeeded` (details
`scheme, kind, death`) is emitted after it and names the death. Opinions caused by a secret
(`swayed`, `blackmailed`, `murdered_kin`) are secret events; `exposed` and `kin_executed` are public. `secret.learned` (secret) lists who learned what; minds read secrets only through
Knowledge. The truth view (`PoliticsSnapshot.schemes`, `.secrets`) is for debug viewers.

| Type | Systems | Actors (kind: role) | Place | details | summary params | Key variants |
|---|---|---|---|---|---|---|
| `marriage.arranged` | diplomacy | character: `groom`, `bride`; house: `groom_house`, `bride_house`; title: `realm_a`, `realm_b` | null | `groom, bride, dowry, purpose, ruler_a, ruler_b` | `purpose`, `dowry` | `marriage.arranged.<purpose>` (`alliance`; templates also carry `heir`, `peace`) |
| `alliance.formed` | diplomacy | alliance: `alliance`; title: `a`, `b`; realm: `a_realm`, `b_realm`; character: `a_leader`, `b_leader`, `spouse_a`, `spouse_b`; house: `a_house`, `b_house` | null | `alliance, a, b, kind, links, marriage` (+ `renewal: true` when a later marriage adds one link to an existing alliance; `links` then holds that one link) | `kind` | none |
| `alliance.ended` | diplomacy | alliance: `alliance`; title: `a`, `b`; realm: `a_realm`, `b_realm`; character: `a_leader`, `b_leader`; house: `a_house`, `b_house` | null | `alliance, reason` | `reason` | `alliance.ended.<reason>` (`death`, `war_between`; templates also `conflict`, `expired`) |
| `alliance.broken` | diplomacy, war | alliance: `alliance`; title: `breaker`, `victim`; character: `breaker_leader`, `victim_leader`; house: `breaker_house`, `victim_house` | null | `alliance, reason, breaker` | `reason` | none (the war declaration follows, caused by it) |
| `war.call` | diplomacy | war: `war`; alliance: `alliance`; title: `caller`, `ally`; realm: `caller_realm`, `ally_realm`; character: `caller_leader`, `ally_leader`; house: `caller_house`, `ally_house` | null | `war, caller, ally, side` | none | none |
| `war.joined` | diplomacy | war: `war`; alliance: `alliance`; title: `caller`, `ally`; realm: `caller_realm`, `ally_realm`; character: `caller_leader`, `ally_leader`; house: `caller_house`, `ally_house` | null | `war, caller, ally, side, titles` | none | none |
| `war.call_refused` | diplomacy | war: `war`; alliance: `alliance`; title: `caller`, `ally`; realm: `caller_realm`, `ally_realm`; character: `caller_leader`, `ally_leader`; house: `caller_house`, `ally_house` | null | `war, caller, ally, side, reason` | `reason` | none |
| `faction.formed` | instability | faction: `faction`; title: `target`; realm: `realm`; character: `leader`, `incumbent`; house: `leader_house` | null | `faction, kind, target, leader, claimant, strength, success, due_turn` | `kind` | none |
| `faction.joined` | instability | faction: `faction`; title: `target`; realm: `realm`; character: `leader`, `liege`, `member`; house: `leader_house`, `liege_house`, `member_house` | null | `faction, member, strength` | `strength` | none |
| `faction.ultimatum` | instability | faction: `faction`; title: `target`; realm: `realm`; character: `leader`, `liege`; house: `leader_house`, `liege_house` | null | `faction, demand, strength` | `strength` | none |
| `faction.conceded` | instability | faction: `faction`; title: `target`; realm: `realm`; character: `leader`, `liege`; house: `leader_house`, `liege_house` | null | `faction, concession` | none | none |
| `faction.dissolved` | instability | faction: `faction`; title: `target`; realm: `realm`; character: `leader`, `liege`; house: `leader_house`, `liege_house` | null | `faction, reason, war` | `reason` | none |
| `crisis.began` | instability | crisis: `crisis`; title: `title`; character: `incumbent`, `claimant`; house: `incumbent_house`, `claimant_house` | null | `crisis, title, incumbent, claimant, reason, faction` | `reason` | none |
| `crisis.settled` | instability | crisis: `crisis`; title: `title`; character: `claimant`; house: `claimant_house` | null | `crisis, outcome` | `outcome` | none |
| `uprising.began` | instability | uprising: `uprising`; realm: `realm`; character: `holder`; house: `holder_house` | the province | `uprising, province, strength, success, ends_turn` | `strength` | none |
| `uprising.crushed` | instability | uprising: `uprising`; realm: `realm`; character: `holder`; house: `holder_house` | the province | `uprising, province` | none | none |
| `uprising.succeeded` | instability | uprising: `uprising`; realm: `realm`; character: `holder`; house: `holder_house` | the province | `uprising, province` | none | none |
| `scheme.started` | intrigue (secret) | scheme: `scheme`; character: `schemer`, `target`; house: `schemer_house`, `target_house` | null | `scheme, kind, schemer, target, accomplices, success, ends_turn, discovery_turn, known_by` | `kind` | none |
| `scheme.succeeded` | intrigue (secret) | scheme: `scheme`; character: `schemer`, `target`; house: `schemer_house`, `target_house` | null | `scheme, kind` | `kind` | none |
| `scheme.failed` | intrigue (secret) | scheme: `scheme`; character: `schemer`, `target`; house: `schemer_house`, `target_house` | null | `scheme, kind, reason` | `reason` | none |
| `scheme.discovered` | intrigue | scheme: `scheme`; character: `schemer`, `target`, `discoverer`; house: `schemer_house`, `target_house`, `discoverer_house` | null | `scheme, kind, discoverer, how` | `kind` | none |
| `secret.learned` | intrigue (secret) | character: `learner`; house: `learner_house` | null | `secret, character, how, source` | `how` | none |
| `blackmail.exacted` | intrigue (secret) | scheme: `scheme`; character: `blackmailer`, `victim`; house: `blackmailer_house`, `victim_house` | null | `scheme, blackmailer, victim, demand, paid` | `paid` | none |

Changed existing types (same shapes, new values):

- `title.passed` `reason` += `usurpation` (a claimant faction or crisis wins), `independence` (a
  freed march becomes its own Crown), `forfeit`. Extra details: `uprising` when a rising caused it.
- `character.died` `cause` += `murder`; new detail `apparent_cause` (`illness`, `mishap`,
  `old_age`) on every death; `apparent_cause == cause` unless a murder was disguised.
- `war.declared` `kind` += `independence`; a declaration against an ally is preceded by
  `alliance.broken` (its `caused_by`).
- `treasury.transferred` `reason` += `dowry`, `gift`, `blackmail`.
- `claim.gained` `reason` += `fabricated` (a fabricate_claim scheme succeeded).
- `realm.founded` `reason` += `independence`; it also belongs to the `instability` system.
- `opinion.formed` `reason` += `exposed`, `passed_over`.

### Values (Step 3c-3e)

| Placeholder | Values |
|---|---|
| `kind` (alliance) | `marriage` |
| `purpose` (marriage.arranged) | `alliance` (3c); `heir`, `peace` reserved |
| `reason` (alliance.ended) | `death`, `war_between` |
| `reason` (war.call_refused) | `busy`, `conflict`, `crowded`, `unwilling` |
| `kind` (faction) | `independence`, `claimant` |
| `reason` (faction.dissolved) | `conceded`, `crushed`, `independence`, `leader_died`, `stale`, `usurped` |
| `reason` (crisis.began) | `passed_over`, `minor_heir` (`partition` reserved) |
| `outcome` (crisis.settled) | `usurped`, `endured`, `conceded`, `claimant_died` |
| `kind` (scheme) | `murder`, `fabricate_claim`, `sway`, `blackmail` |
| `reason` (scheme.failed) | `foiled`, `schemer_died`, `target_dead` |
| `how` (secret.learned) | `discovery`, `rumour` (open) |

## Story beats and arcs (Step 3c)

Beats and arcs are **not events**: they are pure functions of the log (`metrics/stories.py`
`detect_beats`, `metrics/arcs.py` `detect_arcs`), read through `api.story_beats(...)`,
`api.story_arcs(...)` and `api.notable(character)`.

Beat types (`StoryBeat.beat`): `conquest`, `decisive_battle`, `fortress_fell`, `slain_in_battle`,
`bankruptcy`, `dynasty_extinction`, `long_war`, plus (3c) `betrayal` (`alliance.broken`),
`usurpation`, `independence` (`title.passed`), `plot_exposed` (`scheme.discovered`), `execution`,
`assassination` (`character.died` cause `execution` / `murder`) and `uprising_won`.

Arc kinds (`StoryArc.kind`): `feud`, `revolt`, `betrayal`, `war`, `rise`, `fall`, `succession`,
`unlikely_heir`. Id = `"<kind>-<first event id>"`. Status `running` until the story ends or has
had no news for twelve years. `interest` is 0..100 with diminishing returns. Arcs read the whole
log (the narrator's truth view); `secret` is true when a beat comes from a hidden plot or a
disguised murder.

## Step 4a (species, wild monsters, tribes, essence) catalogue

Monsters have two tiers, like commoners. The wild is a crowd tier: a count per species per
province (`Province.wild`), changed only by events. A single monster becomes a character only
when it is *promoted*, and a tribe is a house of monsters that holds land in the ordinary title
tree. Spirit (the ambient spiritual-energy field) is a pure function of the seed and the map, so
it has no event; `essence_now` (the energy a character holds) is set by a yearly bookkeeping
event.

| type | system | actors | place | details | summary params | summary key |
|---|---|---|---|---|---|---|
| `wild.seeded` | genesis | none | null | `wild` (province id as string -> species -> count) | `provinces`, `total` | none |
| `wild.year_tallied` | wildlife (bookkeeping) | none | null | `year, changes` (`[province, species, delta]` rows, the rolls already applied), `total` | `year`, `total` | none |
| `monster.culled` | wildlife | character: `holder` (hold holder, if any); realm: `realm` | province | `province, culls` (species -> count), `total`, `by` (`levy`, `hunters` or `garrison`) | `total`, `species` (largest cull) | none |
| `monster.promoted` | wildlife | character: `chief`; house: `house` | province | `province, species, chief, house, wild_before, chance` | `species` | none |
| `tribe.settled` | genesis, wildlife | character: `chief`; house: `house`; title: `title`; character: `displaced` (if any); house: `displaced_house` | province | `province, species, chief, house, title, displaced, wild_count, origin` (`genesis` or `wild`) | `species`, `origin` | `tribe.settled.<origin>` |
| `essence.year_tallied` | essence (bookkeeping) | none | null | `year, values` (`[character, essence_now]` rows) | `year` | none |

Rules:

* `wild.seeded` is the only place wild counts are created. `wild.year_tallied` carries signed
  deltas (growth, spillover to neighbours), never absolute counts, and a count never goes below 0.
* `monster.culled` is batched: at most one per province per year. Its reducer subtracts `culls`.
* `monster.promoted` takes one monster out of the wild count (`wild` minus 1 for `species`) and is
  followed, in the same turn, by `house.raised` (the tribe's house), `character.appeared` (origin
  `wild`, the chief) and `tribe.settled` caused by it. A chief is only promoted when the tribe can
  settle, so the pair always appears together: promoted tells who rose, settled tells what changed.
* `tribe.settled` is a record (its reducer changes nothing). The land passes in the `title.passed`
  that follows it, with the new reason `tribe`. The displaced holder gets `claim.gained` (reason
  `tribe_seized`) and an `opinion.formed` toward the chief (reason `dispossessed`), so a human
  lord's revenge, a war for the claim, or a march against the tribe grows out of the log.
* A genesis tribe (`origin` `genesis`) has no `monster.promoted`; its `tribe.settled` follows the
  house's genesis `title.passed`.
* `title.passed` reason `tribe` is new. Summary key `title.passed.tribe`.
* `essence.year_tallied` lists only characters whose value changed. A character's capacity is
  `essence` (from `character.appeared`); `essence_now` refills from the spirit of the province
  where the character lives (the seat of the primary title, else the house seat), scaled by the
  species' `magic_affinity`, up to capacity.
* Chronicle: `monster.promoted` and `tribe.settled` are chronicle lines for the chief's house;
  `monster.culled` has no house actor, so it stays out of chronicles; the two
  year_tallied types are bookkeeping and never appear.

### Species roster (Step 4a)

`engine/data/species.json`: three civilised peoples (human, elder, hillfolk), two beast peoples
(fangfolk, hornfolk) and six monster species (ooze, gnarl, brute, scaleling, howler, wyrm). Each
has its own interbreeding group, so a monster never marries a human. New fields: `kind`,
`realm_weight` (how readily genesis gives the people a realm), `wild` (genesis crowd size per
province in good habitat), `promote_at` (crowd size at which a chief can rise) and `temperament`.

### Genesis placement (Step 4a)

With the default `species_mix` and `peoples` true, genesis gives elder, hill and beast peoples a
few realms of their own where the terrain suits them (humans keep the rest), mixes minorities
into every realm, plants a few monster tribes on lone holds, and seeds the wild. `peoples` false
or a custom `species_mix` keeps the older behaviour (species picked per house).

## Chronicle selection

`chronicle(house)` = events with the house as an actor, oldest first, excluding
`opinion.formed`, `title.liege_changed`, `character.fell_ill`, `character.recovered`, `treasury.inherited`, `army.marched`, `army.arrived`, `secret.learned` (they stay
in the log) and every bookkeeping type. `spouse_house` is only an actor of `character.died` (the spouse's own house hears of the death); no other type lists it for in-laws, except `character.married`. (`calendar.*`,
`crowd.year_tallied`). Each line is `render_summary` of the event, with its id.

## Houses (Step 2 rules)

A house is founded (`house.founded`, origin `offshoot`) only when a member's whole line (he, his
spouse, children and grandchildren, married or not) is worth a house: it takes a March or higher
title that does not go to the head's line, or a landed cadet dies and his land passes to his own
line rather than back to the main one. A lone man never founds a house. Spare holds granted to
kin leave the grantee in his house; with no suitable kin a lord keeps them. A household man is
raised to a house (`house.raised`) only when a title has no heir at all. When a woman inherits
her house's primary title, her children and their lines move into her house (`house.line_moved`),
but only those whose father she outranks (the higher-ranked parent's house; a tie goes to the father).
The head and the last member of a house never leave court, and neither does a parent of young
children. `house.extinct` is emitted at the end of the turn, after any title has passed on.

`WorldReader`/`LiveSession` `recent(limit, place=, actor=, type_prefix=, exclude_types=)` returns
the newest events (newest first) for a follow feed; `chronicle(house)` is `None` for an unknown house.

## Species-aware characters (D-29)

Every character has `species` (id from the data-driven species table), `evolution_stage`
(0), `supernatural_traits` (empty), `skills` (tiered supernatural skills, empty) and `essence`
(capacity, the species baseline). Nothing grants skills or traits before Step 4. Voice, Steel,
Ledger, Shadow and Lore are **aptitudes** (`aptitudes` in details and views). Species set the
lifespan, maturity age, fertility, habitat and interbreeding group; two characters may marry
only inside one interbreeding group, and a child of two species takes one parent's species.

## Unchanged from Step 1

`world.created`, `calendar.year_began`, `calendar.season_began`, `province.harvest`,
`province.development_changed` (see docs/engine-loop.md).
