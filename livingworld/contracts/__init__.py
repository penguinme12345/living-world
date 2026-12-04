"""Shared, versioned, pure-data types. The only part of livingworld that viewers may import.

Stdlib only; no engine imports. Readers ignore unknown keys, and enum-like strings are open
(show unknown values as-is). Adding an optional field does not bump a schema_version.
"""

from livingworld.contracts._json import (
    MAX_SAFE_INT,
    ContractError,
    JSONValue,
    dumps,
    ensure_json_safe,
    loads,
)
from livingworld.contracts.events import (
    ENTITY_KINDS,
    EVENT_SCHEMA_VERSION,
    EVENT_TYPE_PATTERN,
    VISIBILITIES,
    ActorRef,
    EntityRef,
    EventPage,
    EventRecord,
    GameDate,
    Summary,
)
from livingworld.contracts.quality import (
    QUALITY_REPORT_SCHEMA,
    QUALITY_REPORT_SCHEMA_VERSION,
    VERDICTS,
    Metric,
    QualityReport,
    ReportSummary,
    RunInfo,
    SeedValue,
    TargetBand,
    compute_summary,
    compute_verdict,
)

__all__ = [
    "ENTITY_KINDS",
    "EVENT_SCHEMA_VERSION",
    "EVENT_TYPE_PATTERN",
    "MAX_SAFE_INT",
    "QUALITY_REPORT_SCHEMA",
    "QUALITY_REPORT_SCHEMA_VERSION",
    "VERDICTS",
    "VISIBILITIES",
    "ActorRef",
    "ContractError",
    "EntityRef",
    "EventPage",
    "EventRecord",
    "GameDate",
    "JSONValue",
    "Metric",
    "QualityReport",
    "ReportSummary",
    "RunInfo",
    "SeedValue",
    "Summary",
    "TargetBand",
    "compute_summary",
    "compute_verdict",
    "dumps",
    "ensure_json_safe",
    "loads",
]
