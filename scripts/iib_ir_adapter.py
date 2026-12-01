"""
iib_ir_adapter.py — wraps the EXISTING IIB parsers (iib_msgflow_parser, iib_esql_parser,
iib_javacompute_scanner, iib_dfdl_parser, iib_scorer) into a common_ir.IntegrationIR, so
IIB participates in the same unified /analyze -> /migration-plan -> /migrate pipeline as
webMethods and Celigo.

This file does NOT change any of the four existing IIB parsers or iib_scorer.py — per the
review against the mapping document, the existing GREEN/AMBER/RED per-artifact scoring in
iib_scorer.py already matches the mapping doc's IIB section (13.4/13.6) closely enough that
it's kept as the authoritative IIB-specific scorer; this adapter only re-expresses its
output as an IntegrationIR for the parts of the pipeline (blueprint, dependency resolution,
validation) that are now source-agnostic.

Usage:
    # whole IIB/ACE application (recommended): every .msgflow / .subflow, ESQL, JavaCompute, DFDL
    python scripts/iib_ir_adapter.py iib-source/OrderApp [--json] [--outline] [--entry com.acme.OrderFlow]
    # single flow (legacy API)
    from iib_ir_adapter import build_ir
    ir = build_ir(flow_name, msgflow_path, esql_paths, java_paths, dfdl_paths)
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from pathlib import Path

import common_ir as ir_mod
import iib_dfdl_parser
import iib_esql_parser
import iib_javacompute_scanner
import iib_msgflow_parser
import iib_scorer

# IIB node/ESQL/Java tier -> which of the six common dimensions it best represents, for the
# cross-source rollup view (analysis-report.md's combined table). The per-artifact IIB
# scoring itself still comes from iib_scorer.py, unchanged.
NODE_TYPE_DIMENSION = {
    "Compute": "transformation",
    "Filter": "orchestration",
    "RouteToLabel": "orchestration",
    "JavaCompute": "transformation",
    "Collector": "orchestration",
    "Aggregate": "orchestration",
    "Database": "connectivity",
    "MQInput": "connectivity",
    "MQOutput": "connectivity",
    "HTTPInput": "connectivity",
    "HTTPRequest": "connectivity",
    "SOAPInput": "connectivity",
    "SOAPRequest": "connectivity",
    "TryCatch": "transactions",
    "SubFlow": "orchestration",
}


def build_ir(
    flow_name: str,
    msgflow_path: Path | None,
    esql_paths: list[Path],
    java_paths: list[Path],
    dfdl_paths: list[Path],
) -> ir_mod.IntegrationIR:
    ir = ir_mod.IntegrationIR(source_platform="iib", source_id=flow_name, business_name=flow_name)

    msgflow_dict = None
    if msgflow_path and msgflow_path.exists():
        graph = iib_msgflow_parser.parse_msgflow(msgflow_path)
        msgflow_dict = iib_msgflow_parser.graph_to_dict(graph)
        for node in graph.nodes:
            ir.steps.append(
                ir_mod.Step(
                    id=node.node_id,
                    type=node.canonical_type,
                    config={"boomi_shape": node.boomi_shape, "tier": node.tier},
                    source_locator=f"{msgflow_path.name}#{node.name}",
                )
            )
            ir_mod.merge_traceability(ir, source_ref=f"{msgflow_path.name}#{node.name}", ir_ref=node.node_id)
            dim = NODE_TYPE_DIMENSION.get(node.canonical_type)
            if dim:
                existing = ir.complexity.dimensions.get(dim)
                if not existing or ir_mod.TIER_RANK[node.tier] > ir_mod.TIER_RANK[existing["tier"]]:
                    ir_mod.score_dimension(ir, dim, node.tier, f"node {node.name} ({node.canonical_type})")

    esql_modules = []
    for p in esql_paths:
        if not p.exists():
            continue
        mods = iib_esql_parser.parse_esql(p)
        esql_modules.extend(iib_esql_parser.modules_to_dict(mods))
        for mod in mods:
            for category, count in mod.statement_counts.items():
                if count:
                    ir.mappings.append(
                        ir_mod.Mapping(source=f"{mod.module_name}.{category}", target="(pending /migration-plan)")
                    )

    java_assessments = []
    for p in java_paths:
        if not p.exists():
            continue
        assessment = iib_javacompute_scanner.scan_java(p)
        java_assessments.append(
            {
                "class_name": assessment.class_name,
                "source_file": assessment.source_file,
                "tier": assessment.tier,
                "rationale": assessment.rationale,
            }
        )
        existing = ir.complexity.dimensions.get("transformation")
        if not existing or ir_mod.TIER_RANK[assessment.tier] > ir_mod.TIER_RANK[existing["tier"]]:
            ir_mod.score_dimension(ir, "transformation", assessment.tier, "; ".join(assessment.rationale))

    dfdl_assessments = []
    for p in dfdl_paths:
        if not p.exists():
            continue
        assessment = iib_dfdl_parser.parse_dfdl(p)
        dfdl_assessments.append(
            {
                "schema_name": assessment.schema_name,
                "tier": assessment.tier,
                "rationale": assessment.rationale,
            }
        )
        for f in assessment.fields:
            ir.contracts.append(
                ir_mod.DataContract(name=f.name, format="flat", schema_ref=assessment.schema_name)
            )
        existing = ir.complexity.dimensions.get("artifacts")
        if not existing or ir_mod.TIER_RANK[assessment.tier] > ir_mod.TIER_RANK[existing["tier"]]:
            ir_mod.score_dimension(ir, "artifacts", assessment.tier, "; ".join(assessment.rationale))

    # Authoritative IIB tier still comes from the existing, unmodified iib_scorer.py.
    flow_score = iib_scorer.score_flow(flow_name, msgflow_dict, esql_modules, java_assessments, dfdl_assessments)
    ir.complexity.tier = flow_score.tier
    ir.unresolved_questions = flow_score.worst_reasons(limit=20)

    return ir


# ----------------------------------------------------------------- application level
def _flow_name(p: Path, root: Path) -> str:
    return ".".join(p.relative_to(root).with_suffix("").parts)


def _match(ref: str, names) -> str | None:
    """'com.acme.Audit' / 'Audit' -> canonical flow name (exact, then unique suffix)."""
    if ref in names:
        return ref
    hits = [n for n in names if n.endswith("." + ref) or n.split(".")[-1] == ref.split(".")[-1]]
    return hits[0] if len(hits) == 1 else None


def _module_key(expr: str) -> str:
    """'esql://routine/com.acme#OrderFlow_Compute.Main' -> 'OrderFlow_Compute'"""
    e = expr.split("#")[-1]
    return re.sub(r"\.Main$", "", e).split(".")[-1]


def parse_application(app_dir: Path, entry_points: list[str] | None = None) -> ir_mod.IntegrationIR:
    from webmethods_parser import build_consolidation
    if not app_dir.exists():
        raise FileNotFoundError(f"IIB application folder not found: {app_dir}")
    ir = ir_mod.IntegrationIR(source_platform="iib", source_id=app_dir.name, business_name=app_dir.name)
    flow_files = sorted(list(app_dir.rglob("*.msgflow")) + list(app_dir.rglob("*.subflow")))
    if not flow_files:
        ir.unresolved_questions.append("No .msgflow / .subflow files found — nothing to migrate (export the complete application / project).")
        ir_mod.score_dimension(ir, "artifacts", "red", "no message flows")
        ir.complexity.rollup()
        return ir
    if list(app_dir.rglob("*.bar")):
        ir.unresolved_questions.append("A .bar file is present — BAR files are not parsed; include the project source (.msgflow/.esql/.java).")

    graphs = {}
    for f in flow_files:
        try:
            graphs[_flow_name(f, app_dir)] = (f, iib_msgflow_parser.parse_msgflow(f))
        except Exception as e:  # noqa: BLE001
            ir.unresolved_questions.append(f"{f.name}: could not be parsed ({e}) — BLOCKER for that flow.")
    modules = {}
    for p in sorted(app_dir.rglob("*.esql")):
        for m in iib_esql_parser.parse_esql(p):
            modules[m.module_name.split(".")[-1]] = m
    java = {}
    for p in sorted(app_dir.rglob("*.java")):
        a = iib_javacompute_scanner.scan_java(p)
        java[a.class_name] = a
    names = set(graphs)

    # call graph: subflow nodes are calls
    service_steps = {}
    for fn, (_, g) in graphs.items():
        service_steps[fn] = []
        for n in g.nodes:
            if n.canonical_type == "SubFlow" and n.subflow_ref:
                tgt = _match(n.subflow_ref, names) or n.subflow_ref
                service_steps[fn].append({"type": "INVOKE", "name": tgt, "attrs": {"SERVICE": tgt}})
    entries = entry_points or sorted(fn for fn, (_, g) in graphs.items()
                                     if any(n.canonical_type in iib_msgflow_parser.INPUT_TYPES for n in g.nodes))
    cons = build_consolidation(service_steps, [], entries)
    ir.consolidation = cons
    s2c = cons.get("service_to_component", {})
    cons["flow_outlines"] = {fn: iib_msgflow_parser.outline(g) for fn, (_, g) in graphs.items()}

    worst = {d: "green" for d in ("orchestration", "transformation", "connectivity", "transactions", "artifacts")}
    why = {d: set() for d in worst}

    def bump(dim, tier, reason):
        if ir_mod.TIER_RANK[tier] > ir_mod.TIER_RANK[worst[dim]]:
            worst[dim] = tier; why[dim] = set()
        if tier == worst[dim] and tier != "green":
            why[dim].add(reason)

    used_modules, used_java = set(), set()
    for integ in cons.get("integrations", []):
        g = graphs[integ["entry_service"]][1]
        inputs = [n for n in g.nodes if n.canonical_type in iib_msgflow_parser.INPUT_TYPES]
        t = inputs[0].canonical_type if inputs else ""
        integ["trigger"] = ("schedule" if t == "TimeoutNotification" else "file" if t in ("FileInput", "FTEInput")
                            else "listener" if t else "unknown")
        integ["is_listener"] = t in ("HTTPInput", "SOAPInput", "WSInput", "RESTInput", "MQInput", "JMSInput", "KafkaConsumer", "SAPInput")
        integ["trigger_node"] = f"{t} {inputs[0].properties}" if inputs else ""

    for fn, (f, g) in graphs.items():
        comp = s2c.get(fn, "")
        tag = f"[{fn}]"
        by_id = {n.node_id: n for n in g.nodes}
        terms = {}
        for c in g.connections:
            terms.setdefault(c.source_node, []).append(c.source_terminal.replace("OutTerminal.", "") + "→" + by_id.get(c.target_node, iib_msgflow_parser.MsgflowNode("", c.target_node, "", "", "", "")).name)
        for n in g.nodes:
            cfg = {"boomi_shape": n.boomi_shape, "tier": n.tier, "source_service": fn, "boomi_component": comp,
                   "node_type": n.canonical_type, "properties": n.properties, "wired": terms.get(n.node_id, [])}
            dim = NODE_TYPE_DIMENSION.get(n.canonical_type, "orchestration")
            if n.canonical_type == "SubFlow":
                tgt = _match(n.subflow_ref or "", names)
                cfg["calls_service"] = tgt or n.subflow_ref
                cfg["calls_component"] = s2c.get(tgt, "") if tgt else ""
                if not tgt:
                    ir.unresolved_questions.append(f"{tag} Subflow '{n.subflow_ref}' (node \"{n.name}\") is not in this application folder. "
                                                   f"BLOCKER: add the shared library / project that contains it.")
            if n.esql_module:
                key = _module_key(n.esql_module)
                mod = modules.get(key)
                cfg["esql_module"] = key
                if mod is None:
                    ir.unresolved_questions.append(f"{tag} {n.canonical_type} node \"{n.name}\" uses ESQL module '{key}', which is not in the folder. "
                                                   f"BLOCKER: the node's logic is unknown until the .esql file is added.")
                else:
                    used_modules.add(key)
                    cfg["esql"] = {"conditions": mod.conditions[:20], "db_operations": mod.db_operations, "propagates": mod.propagates,
                                   "throws": mod.throws, "calls": mod.call_targets, "uses_environment": mod.uses_environment}
                    for sm in mod.set_mappings:
                        ir.mappings.append(ir_mod.Mapping(source=f"{fn}:{sm['source']}", target=sm["target"],
                                                          functions=[sm["kind"]] + ([f"loop over {sm['loop']}"] if sm["loop"] else []),
                                                          default=sm["source"] if sm["kind"] == "constant" else None))
                    for d in mod.db_operations:
                        ir.connections.append(ir_mod.ConnectorOperation(logical_name=f"{fn}:{d['table']}", connector="database",
                                                                        operation=d["op"], secret_ref="<PLACEHOLDER_CREDENTIAL>"))
                    internal = set(mod.procedures) | {p for m in modules.values() for p in m.procedures}
                    for c in mod.call_targets:
                        if c.split(".")[-1] not in internal and c.split(".")[-1] not in mod.java_procedures:
                            ir.unresolved_questions.append(f"{tag} ESQL module '{key}' CALLs '{c}', which is not defined in this application. "
                                                           f"BLOCKER: add the module / library that defines it.")
                    if mod.java_procedures:
                        ir.unresolved_questions.append(f"{tag} ESQL module '{key}' calls Java procedures {mod.java_procedures} — Java code to port (Groovy / map function); review.")
                    if mod.statement_counts.get("WHILE"):
                        bump("orchestration", "amber", "ESQL WHILE loops")
                    if mod.uses_environment:
                        bump("transactions", "amber", "Environment tree state")
            if n.java_class:
                cls = n.java_class.split(".")[-1]
                a = java.get(cls)
                cfg["java_class"] = n.java_class
                if a is None:
                    ir.unresolved_questions.append(f"{tag} JavaCompute node \"{n.name}\" class '{n.java_class}' source is not in the folder. "
                                                   f"BLOCKER: add the Java project source.")
                else:
                    used_java.add(cls)
                    cfg["java"] = {"classification": a.classification, "boomi_target": a.boomi_target, "rationale": a.rationale,
                                   "external_io": a.external_io_hits}
                    bump("transformation", a.tier if a.tier != "red" else "amber", f"JavaCompute {a.classification}")
                    if a.classification == "external_io":
                        ir.unresolved_questions.append(f"{tag} JavaCompute \"{n.name}\" ({cls}) performs external I/O ({', '.join(a.external_io_hits[:4])}) "
                                                       f"— Java code to port as connector operations + Groovy; review.")
            if n.canonical_type not in iib_msgflow_parser.NODE_TYPE_TO_BOOMI and n.canonical_type not in ("SubflowInput", "SubflowOutput"):
                ir.unresolved_questions.append(f"{tag} Node type '{n.canonical_type}' (\"{n.name}\") is not recognised. "
                                               f"BLOCKER: describe its behaviour (or supply the plugin documentation).")
            elif n.canonical_type in iib_msgflow_parser.NODE_TYPE_TO_BOOMI:
                bump(dim, n.tier, n.canonical_type)
            sid = f"{fn}#{n.node_id}:{n.canonical_type}"
            ir.steps.append(ir_mod.Step(id=sid, type=n.canonical_type, config=cfg, source_locator=f"{f.name}#{n.name}"))
            ir_mod.merge_traceability(ir, source_ref=f"{f.name}#{n.name}", ir_ref=sid)
        for up in g.user_properties:
            ir.unresolved_questions.append(f"{tag} User-defined property '{up}' → Boomi process property; its environment value becomes a <PLACEHOLDER_*>.")

    for k, m in modules.items():
        for ep in m.external_properties:
            ir.unresolved_questions.append(f"ESQL EXTERNAL variable '{ep}' (module {k}) → process property; environment value becomes a <PLACEHOLDER_*>.")
    for p in sorted(app_dir.rglob("*.xsd")):
        try:
            a = iib_dfdl_parser.parse_dfdl(p)
            ir.contracts.append(ir_mod.DataContract(name=a.schema_name, format="flat" if a.format_kind != "unknown" else "xml",
                                                    schema_ref=str(p.relative_to(app_dir)), cardinality=f"{len(a.fields)} top-level fields"))
            if a.tier != "green":
                bump("artifacts", a.tier, f"DFDL {a.format_kind}")
        except Exception:  # noqa: BLE001
            ir.contracts.append(ir_mod.DataContract(name=p.stem, format="xml", schema_ref=str(p.relative_to(app_dir))))
    for svc in cons.get("recursive_services", []):
        ir.unresolved_questions.append(f"Subflow '{svc}' is recursive. BLOCKER: confirm the termination before building.")
    for svc in cons.get("unreachable_cycles", []):
        ir.unresolved_questions.append(f"Flow '{svc}' is not reachable from any integration entry point (no input node, not used as a subflow). "
                                       f"BLOCKER: confirm its entry (re-run with --entry) or confirm it is unused.")
    for dim, tier in worst.items():
        ir_mod.score_dimension(ir, dim, tier, ", ".join(sorted(why[dim])) or f"{len(graphs)} flow(s) parsed")
    cons["unused_esql_modules"] = sorted(set(modules) - used_modules)
    cons["unused_java_classes"] = sorted(set(java) - used_java)
    ir.complexity.rollup()
    return ir


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("app_dir", type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--outline", action="store_true")
    ap.add_argument("--entry", action="append")
    a = ap.parse_args()
    try:
        ir = parse_application(a.app_dir, a.entry)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr); return 1
    if a.json:
        print(json.dumps(ir.to_dict(), indent=2)); return 0
    c = ir.consolidation
    print(f"IIB application: {ir.source_id}  [{ir.complexity.tier.upper()}]")
    print(f"  Steps: {len(ir.steps)}  Mappings: {len(ir.mappings)}  Connections: {len(ir.connections)}  Contracts: {len(ir.contracts)}")
    for dim, v in ir.complexity.dimensions.items():
        print(f"  {dim}: {v['tier']} — {v['reason']}")
    for i in c.get("integrations", []):
        print(f"    PROCESS {i['process']} [{i.get('trigger')}] <- {i['source_flow_count']} flow(s); calls: {', '.join(i['calls_shared']) or '-'}")
    for sp in c.get("shared_subprocesses", []):
        print(f"    SUBPROCESS {sp['process']} used by {', '.join(sp['used_by'])}")
    if a.outline:
        for fn, lines in c.get("flow_outlines", {}).items():
            print(f"\n  {fn}:")
            for ln in lines:
                print(f"    {ln}")
    for q in ir.unresolved_questions:
        print(f"  ! {q}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
