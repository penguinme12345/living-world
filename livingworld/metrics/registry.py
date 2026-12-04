"""The metric registry: every world-quality metric, its recipe and its proposed target band.

Each entry is a :class:`livingworld.contracts.Metric` with no value yet. ``status`` is
``pending`` until the plan step named in ``introduced_in_step`` gives it something to measure,
then ``active`` (Step 1: determinism, speed, event-type share, province count, events per year;
computed by :mod:`livingworld.metrics.harness`).
All bands are proposals (``band_confirmed=False``) until Jay confirms them in 02-DECISIONS.md.
Keep ``docs/quality-report.md`` in sync: a test checks every name has a section there.
"""

from __future__ import annotations

from livingworld.contracts import Metric, TargetBand

# Aggregation names (open strings in the contract).
MEAN = "mean_over_seeds"
MAX = "max_over_seeds"
MIN = "min_over_seeds"
FRACTION = "fraction_of_seeds"
ALL = "all_seeds"


def _metric(
    name: str,
    label: str,
    *,
    step: str,
    unit: str,
    aggregation: str,
    low: float | None,
    high: float | None,
    gate: bool,
    description: str,
    how: str,
    active: bool = False,
) -> Metric:
    return Metric(
        name=name,
        label=label,
        description=description,
        how_computed=how,
        unit=unit,
        aggregation=aggregation,
        introduced_in_step=step,
        status="active" if active else "pending",
        target=None if low is None and high is None else TargetBand(min=low, max=high),
        band_confirmed=False,
        gate=gate,
    )


METRICS: tuple[Metric, ...] = (
    # ---- Step 1: world skeleton ---------------------------------------------------------------
    _metric(
        "determinism_replay_match",
        "Same seed replays identically",
        step="1",
        unit="fraction",
        aggregation=ALL,
        low=1.0,
        high=1.0,
        gate=True,
        description="Catches hidden nondeterminism (D-04).",
        how="Per seed: run twice in memory, chaining the state hash and the events of each of the "
        "first 120 turns; 1 if both chains and map hashes match, the event log replayed through "
        "the reducers reproduces the live state hash, and save at turn 37 / reload / continue "
        "to turn 120 matches the unbroken run; else 0. Headline: minimum over seeds.",
        active=True,
    ),
    _metric(
        "turns_per_second",
        "Headless speed",
        step="1",
        unit="turns_per_second",
        aggregation=MIN,
        low=50.0,
        high=None,
        gate=True,
        description="Catches the engine becoming too slow for long runs and evolution.",
        how="Simulated monthly turns divided by wall-clock seconds (perf_counter) of the headless "
        "loop, events committed every 12 turns, excluding worldgen and report writing. Headline: "
        "slowest seed. A gate since Step 2; Step 4 relaxes the floor to 30.",
        active=True,
    ),
    _metric(
        "event_type_max_share",
        "Largest event-type share",
        step="1",
        unit="share",
        aggregation=MAX,
        low=None,
        high=0.35,
        gate=False,
        description="Catches one system dominating the world (the old CivSim was 88% war).",
        how="Per seed: count events by type over the whole run, excluding bookkeeping types "
        "(calendar.*, listed in detail.excluded_types); largest count divided by the rest. "
        "detail.top_type names the type. Headline: worst seed. Not a gate until Step 3: in "
        "Step 1 only harvests and development exist.",
        active=True,
    ),
    _metric(
        "province_count",
        "Provinces on the map",
        step="1",
        unit="count",
        aggregation=ALL,
        low=150.0,
        high=300.0,
        gate=True,
        description="Catches worldgen producing too coarse or too fragmented a map.",
        how="Per seed: provinces generated with the default config (target 200). Headline: the "
        "seed furthest outside the band, or the one closest to an edge when all are inside.",
        active=True,
    ),
    _metric(
        "events_per_year",
        "Events per year",
        step="1",
        unit="count_per_year",
        aggregation=MEAN,
        low=None,
        high=None,
        gate=False,
        description="Informational: how busy the log is; detail.by_type splits it by type.",
        how="All logged events (genesis included) divided by years simulated. Mean over seeds.",
        active=True,
    ),
    # ---- Step 2: people and houses ------------------------------------------------------------
    _metric(
        "reign_length_mean",
        "Mean reign length",
        step="2",
        unit="years",
        aggregation=MEAN,
        low=12.0,
        high=30.0,
        gate=True,
        description="Catches rulers dying too fast (succession churn) or living forever.",
        how="Mean length in years of completed reigns of March and Crown titles, read from the "
        "title.passed events in the log. A reign is the time between a holder taking a title by "
        "a non-genesis event and the next title.passed; genesis holders' reigns are excluded "
        "(their start is unknown), as are reigns still running at the end. Mean over seeds.",
        active=True,
    ),
    _metric(
        "reign_length_short_share",
        "Share of very short reigns",
        step="2",
        unit="share",
        aggregation=MEAN,
        low=None,
        high=0.25,
        gate=False,
        description="Catches succession bugs that a healthy mean can hide.",
        how="Completed reigns shorter than 2 years divided by all completed reigns.",
        active=True,
    ),
    _metric(
        "houses_founded_per_century",
        "Houses founded per century",
        step="2",
        unit="count_per_century",
        aggregation=MEAN,
        low=10.0,
        high=40.0,
        gate=False,
        description="Informational: how fast new houses rise. Proposed band 10-40 (not a gate).",
        how="Houses founded after genesis (offshoots and raised houses), times 100 / years "
        "simulated. About 130 houses exist at the start, so read it against houses_alive.",
        active=True,
    ),
    _metric(
        "houses_extinct_per_century",
        "Houses extinct per century",
        step="2",
        unit="count_per_century",
        aggregation=MEAN,
        low=10.0,
        high=40.0,
        gate=False,
        description="Informational: how fast houses die out. Proposed band 10-40 (not a gate).",
        how="Houses with a house.extinct event, times 100 / years simulated.",
        active=True,
    ),
    _metric(
        "houses_churn",
        "Houses founded and extinct (both happen)",
        step="2",
        unit="count",
        aggregation=MIN,
        low=1.0,
        high=None,
        gate=True,
        description="Catches a frozen world: no house rising, or no house ever dying out.",
        how="Per seed: the smaller of (houses founded after genesis) and (houses extinct). "
        "Headline: worst seed. The Step 2 gate needs at least one of each per seed.",
        active=True,
    ),
    _metric(
        "titles_without_holder",
        "Titles without a living holder",
        step="2",
        unit="count",
        aggregation=MAX,
        low=None,
        high=0.0,
        gate=True,
        description="Catches succession leaving a title vacant.",
        how="Yearly invariant sweep: titles whose holder is missing, dead or out of court, "
        "summed over every sweep. Headline: worst seed.",
        active=True,
    ),
    _metric(
        "orphaned_vassals",
        "Orphaned vassal titles",
        step="2",
        unit="count",
        aggregation=MAX,
        low=None,
        high=0.0,
        gate=True,
        description="Catches broken liege chains.",
        how="Yearly invariant sweep: non-Crown titles whose liege title is missing, does not "
        "outrank them, has no living holder or does not lead to a Crown, summed over every "
        "sweep. Headline: worst seed.",
        active=True,
    ),
    _metric(
        "houses_alive",
        "Houses alive at the end",
        step="2",
        unit="count",
        aggregation=MEAN,
        low=None,
        high=None,
        gate=False,
        description="Informational: the number of houses with living members in court.",
        how="Houses without an extinct turn when the run ends. Mean over seeds.",
        active=True,
    ),
    _metric(
        "realm_count",
        "Independent realms at the end",
        step="2",
        unit="count",
        aggregation=MEAN,
        low=None,
        high=None,
        gate=False,
        description="Informational: independent rulers (one ruler of two Crowns is one realm).",
        how="Distinct living holders of Crown titles when the run ends; detail has min and max.",
        active=True,
    ),
    _metric(
        "characters_alive",
        "Characters alive in court at the end",
        step="2",
        unit="count",
        aggregation=MEAN,
        low=None,
        high=None,
        gate=False,
        description="Informational: the simulated population; drives speed.",
        how="Living characters still in court when the run ends; detail has min and max.",
        active=True,
    ),
    # ---- Step 3: the political world ----------------------------------------------------------
    _metric(
        "event_type_variety",
        "Distinct event types per century",
        step="3",
        unit="count_per_century",
        aggregation=MEAN,
        low=12.0,
        high=None,
        gate=False,
        description="Catches worlds that only do a few things.",
        how="Number of distinct event types seen in each 100-year window, averaged over windows.",
    ),
    _metric(
        "realm_max_map_share_years",
        "Longest run above half the map",
        step="3",
        unit="years",
        aggregation=MAX,
        low=None,
        high=50.0,
        gate=True,
        description="Catches runaway empires.",
        how="Longest consecutive stretch, in years, during which any single realm held more than "
        "50% of provinces. Headline: worst seed.",
    ),
    _metric(
        "border_changes_last_century",
        "Border changes in the final century",
        step="3",
        unit="count",
        aggregation=MIN,
        low=10.0,
        high=None,
        gate=True,
        description="Catches the frozen map (the old CivSim froze after turn 300).",
        how="Number of province owner changes in the final 100 simulated years. Headline: "
        "quietest seed.",
    ),
    _metric(
        "treasury_income_ratio_p05",
        "Treasury vs income, low tail",
        step="3a",
        unit="years_of_income",
        aggregation=MIN,
        low=-3.0,
        high=None,
        gate=True,
        description="Catches debt spiralling without consequence.",
        how="Over all ruler-years: treasury divided by annual income; 5th percentile.",
    ),
    _metric(
        "treasury_income_ratio_p95",
        "Treasury vs income, high tail",
        step="3a",
        unit="years_of_income",
        aggregation=MAX,
        low=None,
        high=5.0,
        gate=True,
        description="Catches meaningless hoards (money that never matters).",
        how="Over all ruler-years: treasury divided by annual income; 95th percentile.",
    ),
    _metric(
        "wars_per_50y",
        "Wars per 50 years",
        step="3b",
        unit="count_per_50y",
        aggregation=MEAN,
        low=1.0,
        high=15.0,
        gate=True,
        description="Catches peace that never breaks, and war spam.",
        how="Wars declared, times 50 / years simulated.",
    ),
    _metric(
        "revolts_per_50y",
        "Revolts per 50 years",
        step="3d",
        unit="count_per_50y",
        aggregation=MEAN,
        low=1.0,
        high=None,
        gate=True,
        description="Catches instability systems that never fire.",
        how="Faction revolts plus uprisings started, times 50 / years simulated.",
    ),
    _metric(
        "successful_plots_per_50y",
        "Successful plots per 50 years",
        step="3e",
        unit="count_per_50y",
        aggregation=MEAN,
        low=1.0,
        high=None,
        gate=True,
        description="Catches intrigue that never succeeds.",
        how="Schemes that reached their goal, times 50 / years simulated.",
    ),
    _metric(
        "succession_crises_per_50y",
        "Succession crises per 50 years",
        step="3d",
        unit="count_per_50y",
        aggregation=MEAN,
        low=1.0,
        high=None,
        gate=True,
        description="Catches successions that are always smooth.",
        how="Successions followed within 2 years by a claimant war or a partition revolt, "
        "times 50 / years simulated.",
    ),
    _metric(
        "story_beats_min_per_type",
        "Fewest story beats of any kind",
        step="3",
        unit="count",
        aggregation=MIN,
        low=3.0,
        high=None,
        gate=True,
        description="Catches story beat types that never happen.",
        how="Per run: count each detected beat type (betrayal, usurpation, ruler assassinated, "
        "house extinction, comeback, fall of a great realm); take the smallest count. "
        "Headline: worst seed.",
    ),
    _metric(
        "betrayals_per_century",
        "Betrayals and reversals per century",
        step="3c",
        unit="count_per_century",
        aggregation=MEAN,
        low=1.0,
        high=None,
        gate=False,
        description="Catches worlds that are too polite or predictable.",
        how="Alliances ended by betrayal plus detected reversal beats, times 100 / years.",
    ),
    # ---- Step 4: truth vs belief --------------------------------------------------------------
    _metric(
        "false_belief_share",
        "Share of false beliefs",
        step="4",
        unit="share",
        aggregation=MEAN,
        low=0.05,
        high=0.30,
        gate=True,
        description="Catches the signature going quiet (no false beliefs) or turning to noise.",
        how="Sampled yearly: beliefs held by living characters that contradict the event log, "
        "divided by all beliefs held; mean over samples.",
    ),
    _metric(
        "false_belief_decision_share",
        "Decisions driven by false beliefs",
        step="4",
        unit="share",
        aggregation=MEAN,
        low=0.02,
        high=0.20,
        gate=False,
        description="Checks false beliefs actually change what people do.",
        how="Notable decisions whose deciding belief was false, divided by all notable decisions.",
    ),
    _metric(
        "false_belief_war_runs",
        "Runs with a war or murder from a false belief",
        step="4",
        unit="fraction",
        aggregation=FRACTION,
        low=0.5,
        high=None,
        gate=True,
        description="The core test: a war started by a lie, traceable to its origin.",
        how="Fraction of seeds with at least one war or murder whose deciding belief was false "
        "and traces back to a lie, forgery or rumour distortion.",
    ),
    # ---- Step 5: drama director ---------------------------------------------------------------
    _metric(
        "story_density",
        "Years with live story threads",
        step="5",
        unit="share",
        aggregation=MEAN,
        low=0.9,
        high=None,
        gate=True,
        description="Catches long stretches with nothing to watch.",
        how="Share of simulated years in which at least 3 entities are above the director's "
        "interest threshold.",
    ),
    _metric(
        "promoted_house_runs",
        "Runs with a house founded by a promoted commoner",
        step="5",
        unit="fraction",
        aggregation=FRACTION,
        low=0.2,
        high=None,
        gate=True,
        description="Checks ordinary people can rise.",
        how="Fraction of 300-year seeds where a promoted commoner's family founded a house.",
    ),
    _metric(
        "lod_metric_drift",
        "Metric drift with level of detail on",
        step="5",
        unit="share",
        aggregation=MAX,
        low=None,
        high=0.10,
        gate=True,
        description="Catches level-of-detail shortcuts changing the world's outcomes.",
        how="Run the same seeds with LOD on and off; largest relative change among the other "
        "active metrics' headline values.",
    ),
    # ---- Step 6+: sketched ---------------------------------------------------------------------
    _metric(
        "llm_valid_reply_rate",
        "Valid LLM replies",
        step="6",
        unit="share",
        aggregation=MIN,
        low=0.95,
        high=None,
        gate=True,
        description="Catches illegal or unparseable protagonist choices.",
        how="Replies that parse and name an action from the menu, divided by all LLM calls "
        "(before retry).",
    ),
    _metric(
        "llm_decisions_per_century",
        "LLM decisions per century",
        step="6",
        unit="count_per_century",
        aggregation=MAX,
        low=None,
        high=400.0,
        gate=True,
        description="Catches budget overruns (D-06: a few hundred per century).",
        how="Protagonist LLM calls, times 100 / years simulated. Band set from the Step 0 "
        "benchmark.",
    ),
    _metric(
        "doctrine_families_alive",
        "Doctrine families alive",
        step="7",
        unit="count",
        aggregation=MIN,
        low=2.0,
        high=None,
        gate=True,
        description="Catches one strategy taking over (D-07).",
        how="Distinct doctrine families with at least one living house at the end of the run.",
    ),
)

_BY_NAME = {m.name: m for m in METRICS}


def get(name: str) -> Metric:
    """Registry entry by name (raises KeyError if unknown)."""
    return _BY_NAME[name]


def names() -> list[str]:
    return [m.name for m in METRICS]
