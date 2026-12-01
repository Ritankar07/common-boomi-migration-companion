"""
iib_scorer.py — aggregate the outputs of iib_msgflow_parser, iib_esql_parser,
iib_javacompute_scanner, and iib_dfdl_parser into a single GREEN/AMBER/RED score per flow,
per the rubric in .github/copilot-instructions.md.

A flow's score is the maximum severity across every artifact it contains. This module is a
library (used by /analyze and /feasibility-detail) and also runnable standalone against a
flow's already-generated parser JSON files for ad-hoc re-scoring.

Usage (library):
    from iib_scorer import score_flow
    result = score_flow(msgflow_graph_dict, esql_modules, java_assessments, dfdl_assessments)

Usage (CLI, re-scoring from saved JSON):
    python scripts/iib_scorer.py --msgflow flow.json --esql mod1.json mod2.json \
        --java Node1.json --dfdl Schema.json
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

TIER_RANK = {"green": 0, "amber": 1, "red": 2}


@dataclass
class ScoredArtifact:
    artifact_type: str  # "msgflow_node" | "esql_module" | "javacompute" | "dfdl_schema"
    name: str
    tier: str
    reason: str


@dataclass
class FlowScore:
    flow_name: str
    tier: str
    artifacts: list[ScoredArtifact] = field(default_factory=list)

    def worst_reasons(self, limit: int = 5) -> list[str]:
        non_green = [a for a in self.artifacts if a.tier != "green"]
        non_green.sort(key=lambda a: TIER_RANK[a.tier], reverse=True)
        return [f"[{a.tier.upper()}] {a.artifact_type} '{a.name}': {a.reason}" for a in non_green[:limit]]


def score_flow(
    flow_name: str,
    msgflow_dict: dict | None = None,
    esql_modules: list[dict] | None = None,
    java_assessments: list[dict] | None = None,
    dfdl_assessments: list[dict] | None = None,
) -> FlowScore:
    result = FlowScore(flow_name=flow_name, tier="green")

    if msgflow_dict:
        for node in msgflow_dict.get("nodes", []):
            tier = node.get("tier", "red")
            reason = f"node type {node.get('canonical_type')} -> {node.get('boomi_shape')}"
            result.artifacts.append(
                ScoredArtifact("msgflow_node", node.get("name", "?"), tier, reason)
            )
        for unrecognized in msgflow_dict.get("unrecognized_types", []):
            result.artifacts.append(
                ScoredArtifact(
                    "msgflow_node",
                    unrecognized,
                    "red",
                    "unrecognized node type — no known Boomi shape mapping",
                )
            )

    for mod in esql_modules or []:
        reason = "; ".join(mod.get("tier_reasons", [])) or "straightforward ESQL"
        result.artifacts.append(
            ScoredArtifact("esql_module", mod.get("module_name", "?"), mod.get("tier", "red"), reason)
        )

    for java in java_assessments or []:
        reason = "; ".join(java.get("rationale", []))
        result.artifacts.append(
            ScoredArtifact("javacompute", java.get("class_name", "?"), java.get("tier", "red"), reason)
        )

    for dfdl in dfdl_assessments or []:
        reason = "; ".join(dfdl.get("rationale", []))
        result.artifacts.append(
            ScoredArtifact("dfdl_schema", dfdl.get("schema_name", "?"), dfdl.get("tier", "red"), reason)
        )

    if result.artifacts:
        result.tier = max((a.tier for a in result.artifacts), key=lambda t: TIER_RANK[t])
    return result


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--flow-name", required=True)
    parser.add_argument("--msgflow", type=Path, help="Path to iib_msgflow_parser --json output")
    parser.add_argument("--esql", type=Path, nargs="*", default=[], help="Paths to iib_esql_parser --json outputs")
    parser.add_argument("--java", type=Path, nargs="*", default=[], help="Paths to iib_javacompute_scanner --json outputs")
    parser.add_argument("--dfdl", type=Path, nargs="*", default=[], help="Paths to iib_dfdl_parser --json outputs")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    msgflow_dict = _load_json(args.msgflow) if args.msgflow else None
    esql_modules = [m for p in args.esql for m in _load_json(p)] if args.esql else []
    java_assessments = [_load_json(p) for p in args.java]
    dfdl_assessments = [_load_json(p) for p in args.dfdl]

    result = score_flow(args.flow_name, msgflow_dict, esql_modules, java_assessments, dfdl_assessments)

    if args.json:
        out = asdict(result)
        print(json.dumps(out, indent=2))
    else:
        print(f"Flow: {result.flow_name}  [{result.tier.upper()}]")
        for reason in result.worst_reasons(limit=20):
            print(f"  - {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
