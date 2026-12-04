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

## Chronicle selection

`chronicle(house)` = events with the house as an actor, oldest first, excluding
`opinion.formed`, `title.liege_changed`, `character.fell_ill`, `character.recovered` (they stay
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
