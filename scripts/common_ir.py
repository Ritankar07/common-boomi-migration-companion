"""
common_ir.py — the technology-neutral Intermediate Representation (IR) that is the contract
between source-specific parsers (IIB/webMethods/Celigo) and Boomi generation, per
`references/migration-mapping/celigo-webmethods-iib-mapping.md` section 4.

Do not generate Boomi components directly from raw source artifacts — build this IR first.
This is what makes the framework a *single* migration framework with source-specific
adapters, rather than three separate scripts: `/analyze`, `/migration-plan`, and `/migrate`
all operate on an IntegrationIR regardless of which source platform produced it.

Core IR entities (mapping doc 4.1): Integration, Trigger, Data contract, Step, Mapping,
Connector operation, Error behavior, State, Nonfunctional, Traceability.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

SourcePlatform = Literal["iib", "webmethods", "celigo", "tibco", "tdd", "microservice"]
Tier = Literal["green", "amber", "red"]

TIER_RANK = {"green": 0, "amber": 1, "red": 2}

# The six complexity dimensions from mapping doc section 4.3, used by webMethods and Celigo
# (and available to IIB, though IIB keeps its own existing node/ESQL/Java/DFDL-specific
# scorer in iib_scorer.py per "reuse wherever possible, don't rewrite working IIB
# functionality" — this dimension table exists here for the two new sources plus any
# cross-source rollup reporting).
COMPLEXITY_DIMENSIONS = [
    "orchestration",
    "transformation",
    "connectivity",
    "transactions",
    "artifacts",
    "testing",
]


@dataclass
class Trigger:
    type: str  # schedule | api | listener | webhook | file | manual
    configuration: dict = field(default_factory=dict)


@dataclass
class DataContract:
    name: str
    format: str  # json | xml | flat | binary
    schema_ref: str | None = None
    sample_ref: str | None = None
    cardinality: str | None = None


@dataclass
class Step:
    id: str
    type: str  # extract | map | decision | invoke | load | loop | error
    config: dict = field(default_factory=dict)
    source_locator: str | None = None  # exact source file/object this step came from


@dataclass
class Mapping:
    source: str
    target: str
    functions: list[str] = field(default_factory=list)
    default: str | None = None
    lookup: str | None = None
    condition: str | None = None


@dataclass
class ConnectorOperation:
    logical_name: str
    connector: str
    endpoint: str | None = None
    operation: str | None = None
    secret_ref: str | None = None  # NEVER an actual secret value — a placeholder/reference


@dataclass
class ErrorBehavior:
    catch_scope: str | None = None
    retry: dict = field(default_factory=dict)
    handler: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)


@dataclass
class StateInfo:
    delta: dict = field(default_factory=dict)
    cache: dict = field(default_factory=dict)
    correlation: dict = field(default_factory=dict)
    idempotency: dict = field(default_factory=dict)


@dataclass
class TraceabilityEntry:
    source_ref: str
    ir_ref: str
    target_ref: str | None = None  # filled in once a Boomi component is generated


@dataclass
class ComplexityScore:
    tier: Tier = "green"
    dimensions: dict = field(default_factory=dict)  # dimension -> (tier, reason)

    def rollup(self) -> None:
        if not self.dimensions:
            return
        self.tier = max((v["tier"] for v in self.dimensions.values()), key=lambda t: TIER_RANK[t])


@dataclass
class IntegrationIR:
    source_platform: SourcePlatform
    source_id: str
    business_name: str = ""
    trigger: Trigger | None = None
    contracts: list[DataContract] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    mappings: list[Mapping] = field(default_factory=list)
    connections: list[ConnectorOperation] = field(default_factory=list)
    errors: ErrorBehavior = field(default_factory=ErrorBehavior)
    state: StateInfo = field(default_factory=StateInfo)
    traceability: list[TraceabilityEntry] = field(default_factory=list)
    complexity: ComplexityScore = field(default_factory=ComplexityScore)
    unresolved_questions: list[str] = field(default_factory=list)
    # Source-flow -> Boomi-component consolidation plan (webMethods: one process per
    # integration entry point + shared subprocesses). Empty for sources that don't need it.
    consolidation: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @staticmethod
    def from_dict(d: dict) -> "IntegrationIR":
        ir = IntegrationIR(source_platform=d["source_platform"], source_id=d["source_id"])
        ir.business_name = d.get("business_name", "")
        if d.get("trigger"):
            ir.trigger = Trigger(**d["trigger"])
        ir.contracts = [DataContract(**c) for c in d.get("contracts", [])]
        ir.steps = [Step(**s) for s in d.get("steps", [])]
        ir.mappings = [Mapping(**m) for m in d.get("mappings", [])]
        ir.connections = [ConnectorOperation(**c) for c in d.get("connections", [])]
        if d.get("errors"):
            ir.errors = ErrorBehavior(**d["errors"])
        if d.get("state"):
            ir.state = StateInfo(**d["state"])
        ir.traceability = [TraceabilityEntry(**t) for t in d.get("traceability", [])]
        if d.get("complexity"):
            ir.complexity = ComplexityScore(**d["complexity"])
        ir.unresolved_questions = d.get("unresolved_questions", [])
        ir.consolidation = d.get("consolidation", {})
        return ir

    @staticmethod
    def from_json(path: Path) -> "IntegrationIR":
        return IntegrationIR.from_dict(json.loads(path.read_text(encoding="utf-8")))


def score_dimension(ir: IntegrationIR, dimension: str, tier: Tier, reason: str) -> None:
    """Record one dimension's tier + reason. Call once per dimension from a source adapter,
    then call ir.complexity.rollup() to compute the overall tier as the worst dimension."""
    ir.complexity.dimensions[dimension] = {"tier": tier, "reason": reason}


def merge_traceability(ir: IntegrationIR, source_ref: str, ir_ref: str, target_ref: str | None = None) -> None:
    ir.traceability.append(TraceabilityEntry(source_ref=source_ref, ir_ref=ir_ref, target_ref=target_ref))
