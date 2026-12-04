# Naming and setting note

*Step 0 deliverable. Draft for Jay to confirm or change. Everything here is original; nothing is borrowed from Crusader Kings, RimWorld or Dwarf Fortress.*

## Setting (proposal)

**Working setting name: the Saltreach.** A single large landmass of river valleys, marshes, uplands and salt coasts. Pre-gunpowder, low technology, and **no magic**. The only "magic" in the world is what people believe: myths, prophecies and forged ancestries are social facts, never physical ones. That keeps the simulation honest (the one rule, D-04) and puts all the wonder into the truth-vs-belief layer (D-03).

Why this shape:
- Rivers and coasts give the map natural trade routes, borders and choke points, which matter for war and for how rumours travel.
- Salt is the setting's signature good: it preserves food, so it ties the simple economy (Step 3a) to famine, trade and wealth without needing production chains.
- No fixed lore or "chosen" factions. Every world is generated; the setting only fixes the tone and the vocabulary.

## Vocabulary

Our own words for genre ideas, so the game doesn't read like a re-skin.

| Concept | Our term | Notes |
|---|---|---|
| Smallest land title (one province) | **Hold** | Held by a *holder* |
| Middle title | **March** | Several holds |
| Top title | **Crown** | A realm; its ruler is *the Crowned* |
| Dynasty / family line | **House** | Cadet branches are *offshoots* |
| Founder of a house | **Rootfather / Rootmother** | Recorded in myths, often inflated |
| Vassal-to-liege bond | **Oath** | Breaking it is *oathbreaking* (a story beat) |
| Court historian | **Chronicler** | Writes *annals* for a patron |
| Collective re-telling of family history | **The Telling** | Happens on succession (Step 4 myths) |
| In-world calendar | Years *after the Founding* (AF), 12 months | Monthly turns (D-12) |
| Currency | **Marks** | Silver marks |

Vocabulary is config, not hard-coded, so it can change without touching the engine.

## Name generation approach

- **Phonotactic generators per culture-group.** Each group has its own onset, vowel and coda tables plus a syllable-count distribution, so names from one region sound related and different regions sound distinct. Three to four groups at start (e.g. a soft river-valley group, a harsh upland group, a sibilant coastal group). Groups are generated data, not real-world languages.
- **Seeded and deterministic.** Names come from the world seed through the naming system's own RNG stream, so a seed always produces the same names (D-04).
- **Places first, houses from places.** Provinces get names first; many houses are named for their seat ("House Varreth of Varreth Hold"), some for founders or deeds ("the Saltborn"). Epithets ("the Patient", "Oathbreaker") are earned from logged events, never random.
- **Family resemblance.** Children are often named for ancestors or a parent's name stem, which makes family trees readable and lets myths confuse namesakes.
- **Blocklist check.** A test rejects generated names that match a blocklist of well-known names from other games, major fiction and real historical dynasties, plus offensive strings.

## Out of bounds

No names, titles, traits, art or signature mechanics copied from Crusader Kings III, RimWorld or Dwarf Fortress. Genre conventions (houses, vassals, succession laws) are fine; their specific implementations, trait lists and wording are not.

## Open for Jay

- Keep "the Saltreach" and the Hold / March / Crown vocabulary, or pick something else?
- "Living World" stays the working title of the game until a real name is chosen.
