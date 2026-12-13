"""
feasibility_report.py — can the selected integrations be built in Boomi, and at what cost?
(/feasibility-study)

For each integration it checks every source construct and every connection against the
Boomi reference material in references/ (synced from OfficialBoomi/bc-integration), and
combines that with the analysis: complexity, readiness gaps (blockers), RED patterns and
custom code. Output:
  .migration-staging/<plan-key>/MigrationPlan/feasibility-report.md   (+ .json)

Verdicts per integration:
  FEASIBLE                     every construct and connector maps to a documented Boomi capability
  FEASIBLE WITH CONDITIONS     buildable, with review items, connectors without a bundled
                               reference (verify in the connector catalogue / Marketplace),
                               or AMBER complexity
  FEASIBLE WITH PLACEHOLDERS   buildable now; some logic is unknown and is built as placeholder
                               processes that must be replaced before PROD
  FEASIBLE AFTER REDESIGN      a construct with no direct Boomi equivalent (transactions /
                               checkpoints) needs an agreed redesign first
  PENDING DOCUMENTATION LOOKUP a gap about a well-known application is still to be looked up
                               in official documentation
  BLOCKED - MOST LOGIC UNKNOWN more of the logic is unknown than the C22 threshold allows; not built
  BLOCKED - INFORMATION NEEDED blocked for another reason (nothing to put a placeholder in, or
                               kept blocking by the architect)
  NOT FEASIBLE IN BOOMI AS-IS  a pattern Boomi does not support (streaming sockets, ML inference,
                               session state, OS calls ...): needs a different home or redesign

Usage:
  python scripts/feasibility_report.py --flow-name <plan-key> [--integration MAIN_x ...]
  (default: the integrations in .migration-staging/_inventory/selected-flows.md, else all)
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from pathlib import Path

import boomi_common as common
import asis_doc as asis

REF = common.REPO_ROOT / "references"

# Boomi capability catalogue: (capability, regex over source text + proposed Boomi target, reference files)
CAPABILITIES = [
    ("Listener / API endpoint", r"listener|wss|web ?service|api service|webhook|wsinput|httpinput|http input|soapinput|endpoint|\bapi\b",
     ["components/web_services_server_start_shape_operation.md", "components/api_service_component.md", "steps/start_step.md"]),
    ("Schedule / start", r"schedul|timer|cron|startup|start shape|\bstarter\b",
     ["steps/start_step.md", "components/process_component.md"]),
    ("Map / transformation", r"\bmap\b|mapper|mapping|compute|transform|mapcopy|mapset",
     ["steps/map_step.md", "components/map_component.md", "components/map_component_functions.md"]),
    ("XSLT", r"xslt|stylesheet", ["components/xslt_stylesheet_component.md"]),
    ("Decision", r"decision|filter|\bif\b|condition|branch on|choice|xpath-transition",
     ["steps/decision_step.md"]),
    ("Route", r"route|switch|routetolabel|router", ["steps/route_step.md"]),
    ("Branch (parallel paths)", r"\bbranch\b|parallel|fan-?out", ["steps/branch_step.md"]),
    ("Loop / batching", r"\bloop|repeat|for-?each|iterate|batch|split|group",
     ["steps/flow_control_step.md", "steps/data_process_step.md", "steps/process_call_step.md"]),
    ("Error handling", r"catch|try|throw|exception|error|failure|retry",
     ["steps/try_catch_step.md", "steps/exception_step.md"]),
    ("Sub-process call", r"process call|subflow|sub-?process|callprocess|call process|invoke .*\.|common_",
     ["steps/process_call_step.md"]),
    ("Dynamic routing to processes", r"process route|dynamic dispatch", ["steps/process_route_step.md", "components/process_route_component.md"]),
    ("Properties / variables", r"set properties|variable|pipeline|global|property|header|context",
     ["steps/set_properties_step.md", "components/process_property_component.md"]),
    ("Message / payload build", r"\bmessage\b|template|compose|reply|response", ["steps/message_step.md", "steps/return_documents_step.md"]),
    ("Custom code", r"java|javacompute|groovy|javascript|script|hook|\.py\b|c#|algorithm",
     ["steps/data_process_custom_scripting.md", "components/process_script_component.md", "components/map_script_component.md"]),
    ("Lookup / cross reference", r"lookup|cross ?ref|xref|code table", ["components/cross_reference_table_component.md"]),
    ("Cache", r"cache", ["steps/document_cache_steps.md", "components/document_cache_component.md"]),
    ("Change detection", r"find changes|delta|changed records|diff", ["steps/find_changes_step.md"]),
    ("Logging / notify", r"\blog|notify|debuglog|trace|audit", ["steps/notify_step.md"]),
    ("Business rules", r"business rule|validation rule|validate", ["steps/business_rules_step.md"]),
    ("Stop / end", r"\bstop\b|\bend\b|exit", ["steps/stop_step.md"]),
    ("Flat file / EDI profiles", r"flat ?file|csv|fixed width|dfdl|edi|x12|edifact|hl7",
     ["components/flat_file_profile_component.md", "components/edi_profile_component.md", "components/hl7_profile_component.md"]),
    ("JSON / XML profiles", r"json|xml|xsd|schema|document type|dto|record", ["components/json_profile_component.md", "components/xml_profile_component.md"]),
]

# Connectivity: protocol (from the source) -> Boomi connector references. [] = no bundled reference.
CONNECTORS = {
    "HTTP / REST": ["components/http_client_component.md", "steps/rest_connector_step.md"],
    "SOAP": ["components/http_client_component.md"],
    "Database": ["steps/databasev2_connector_step.md", "components/databasev2_connection_component.md"],
    "File / FTP": ["steps/sftp_connector_step.md", "steps/diskv2_connector_step.md", "steps/mft_v2_connector_step.md"],
    "Mail": ["components/mail_component.md", "steps/mail_imap_connector_step.md"],
    "Salesforce": ["steps/salesforce_connector_step.md", "components/salesforce_connection_component.md"],
    "SAP": ["steps/boomi_for_sap_step.md", "platform_entities/boomi_for_sap.md"],
    "Messaging": ["steps/event_streams_steps.md", "platform_entities/event_streams.md"],
    "Schedule": ["steps/start_step.md"],
}
MESSAGING_NOTE = ("Boomi Event Streams is documented; JMS / IBM MQ / Kafka / AMQP connectors exist in Boomi but "
                  "have no bundled reference here - verify the connector (and broker version) in the connector "
                  "catalogue or with /marketplace")

TRANSACTION_NOTE = ("Boomi has no distributed (XA) transactions or checkpoint / restart: design idempotent steps and "
                    "compensation (references/BOOMI_THINKING.md, databasev2 connector operation)")

SIZE = ["S", "M", "L", "XL"]


def ref_ok(rel: str) -> bool:
    return (REF / rel).is_file()


def selected(key: str) -> list[str]:
    p = common.INVENTORY_DIR / "selected-flows.md"
    if not p.exists():
        return []
    return sorted(set(re.findall(r"\bMAIN_[A-Za-z0-9_]+", p.read_text(encoding="utf-8"))))


def text_of(step: dict) -> str:
    c = step.get("config") or {}
    return (" ".join([str(step.get("type", "")), str(step.get("id", ""))] +
                     [str(v) for v in c.values() if isinstance(v, (str, int, float))])).lower()


def check_construct(step: dict, role: str = "", proto: str = "") -> tuple[str, list[str], str]:
    t = text_of(step)
    caps = CAPABILITIES
    if role == "trigger":
        caps = [x for x in CAPABILITIES if x[0] in ("Listener / API endpoint", "Schedule / start")]
        if proto in ("Messaging", "File / FTP", "Database", "Mail", "Salesforce", "SAP"):
            refs = [r for r in CONNECTORS.get(proto, []) if ref_ok(r)]
            return f"{proto} listener / poll", refs, "documented" if refs else "no bundled reference"
    elif role in ("call", "ingress", "egress") and proto and proto != "Application":
        refs = [r for r in CONNECTORS.get(proto, []) if ref_ok(r)]
        return f"{proto} connector operation", refs, "documented" if refs else "no bundled reference"
    by_role = {"loop": "Loop / batching", "decision": "Decision", "map": "Map / transformation",
               "error": "Error handling", "reply": "Message / payload build"}
    if role in by_role:
        cap = by_role[role]
        refs = next(r for c_, _, r in CAPABILITIES if c_ == cap)
        if role == "decision" and re.search(r"route|switch|routetolabel|router", t):
            cap, refs = "Route", next(r for c_, _, r in CAPABILITIES if c_ == "Route")
        have = [r for r in refs if ref_ok(r)]
        return cap, have, "documented" if have else "no bundled reference"
    for cap, rx, refs in caps:
        if re.search(rx, t):
            have = [r for r in refs if ref_ok(r)]
            return cap, have, "documented" if have else "no bundled reference"
    return "-", [], "unmapped - expert review"


def size_of(steps: int, tier: str, conditions: int) -> str:
    base = 0 if steps <= 8 else 1 if steps <= 20 else 2 if steps <= 40 else 3
    base += {"green": 0, "amber": 1, "red": 2}.get(tier, 1) + (1 if conditions > 3 else 0)
    return SIZE[min(base, 3)]


def assess(key: str, only: list[str] | None) -> dict:
    ir = asis.load_ir(key)
    asis.set_systems(ir)
    rd_path = common.plan_dir(key) / "readiness.json"
    readiness = json.loads(rd_path.read_text(encoding="utf-8")) if rd_path.exists() else {}
    gaps = readiness.get("gaps", [])
    comps = readiness.get("components", {})
    cons = ir.get("consolidation") or {}
    internal = set((cons.get("service_to_component") or {}).keys())
    ints = asis.integrations(ir)
    single = len(ints) == 1
    names = only or selected(key) or [i["process"] for i in ints]
    global_tier = (ir.get("complexity") or {}).get("tier", "amber")
    dims = (ir.get("complexity") or {}).get("dimensions") or {}
    out = []
    for integ in ints:
        name = integ["process"]
        if name not in names:
            continue
        _, flat = asis.build_tree(asis.steps_for(ir, integ, single), internal)
        tier = integ.get("tier") or global_tier
        rows, conditions, redesign, notfeasible = [], [], [], []
        for n in flat:
            proto = asis.protocol_of(n.step, str(integ.get("trigger") or "") if n.role == "trigger" else "")
            cap, refs, status = check_construct(n.step, n.role, proto)
            rows.append({"step": n.title, "kind": n.role, "boomi": (n.step.get("config") or {}).get("boomi_target")
                         or (n.step.get("config") or {}).get("boomi_shape") or "-",
                         "capability": cap, "references": refs, "status": status})
            if status != "documented":
                conditions.append(f"'{n.title}': {status}")
        conns = []
        for n in flat:
            if not getattr(n, "external", False) and n.role not in ("trigger", "ingress", "egress"):
                continue
            proto = asis.protocol_of(n.step, str(integ.get("trigger") or "") if n.role == "trigger" else "")
            refs = [r for r in CONNECTORS.get(proto, []) if ref_ok(r)]
            note = MESSAGING_NOTE if proto == "Messaging" else ("" if refs else
                   "no bundled reference: confirm the Boomi connector in the catalogue or with /marketplace")
            conns.append({"endpoint": asis.system_of(n.step), "direction": n.role, "protocol": proto,
                          "references": refs, "note": note})
            if note:
                conditions.append(f"{proto} '{asis.system_of(n.step)}': {note}")
        mine, todo = {name}, list((comps.get(name) or {}).get("uses", []))   # + the Common_ subprocesses it calls
        while todo:
            u = todo.pop()
            if u not in mine:
                mine.add(u)
                todo += (comps.get(u) or {}).get("uses", [])
        my_gaps = [g for g in gaps if mine & set(g.get("components") or []) or not g.get("components")]
        # A placeholder process lets the pipeline be built, but the logic is still missing: for
        # feasibility it is listed as a blocker, named with its stand-in. A gap still waiting for
        # its documentation lookup is listed too.
        blockers = [g if g["severity"] in ("BLOCKER", "LOOKUP") else
                    {**g, "finding": f"{g['finding']} (built for now as placeholder process {g.get('placeholder_process')})"}
                    for g in my_gaps if g["severity"] in ("BLOCKER", "PLACEHOLDER_PROCESS", "LOOKUP")]
        hard = [g for g in my_gaps if g["severity"] == "BLOCKER"]
        lookups = [g for g in my_gaps if g["severity"] == "LOOKUP"]
        stand_ins = [g for g in my_gaps if g["severity"] == "PLACEHOLDER_PROCESS"]
        reviews = [g for g in my_gaps if g["severity"] == "REVIEW"]
        for g in blockers:
            if g["category"] == "not-a-boomi-pattern":
                notfeasible.append(g)
            elif g["category"] == "transaction-redesign":
                redesign.append(g)
        conditions += [f"review {g['id']}: {g['finding']}" for g in reviews]
        if tier == "amber":
            conditions.append("AMBER complexity: " + "; ".join(f"{k}: {v.get('reason')}" for k, v in dims.items()
                                                                if v.get("tier") == "amber")[:300])
        conditions = list(dict.fromkeys(conditions))   # one line per distinct condition
        conns = list({(x["endpoint"], x["direction"], x["protocol"]): x for x in conns}.values())
        conditions += [f"look up {g['id']} in official {', '.join(g['lookup']['apps'])} / Boomi documentation" for g in lookups]
        conditions += [f"replace placeholder process {g.get('placeholder_process')} ({g['id']}) before PROD" for g in stand_ins]
        conditions = list(dict.fromkeys(conditions))
        status_ = (comps.get(name) or {}).get("status", "")
        if notfeasible:
            verdict = "NOT FEASIBLE IN BOOMI AS-IS"
        elif status_ == "BLOCKED" and [g for g in hard if g not in redesign]:
            verdict = "BLOCKED - MOST LOGIC UNKNOWN" if any("most of the logic" in g.get("blocked_reason", "") for g in hard) \
                else "BLOCKED - INFORMATION NEEDED"
        elif lookups:
            verdict = "PENDING DOCUMENTATION LOOKUP"
        elif [g for g in stand_ins if g["category"] != "transaction-redesign"]:
            verdict = "FEASIBLE WITH PLACEHOLDERS"
        elif redesign:
            verdict = "FEASIBLE AFTER REDESIGN"
        elif conditions or tier != "green":
            verdict = "FEASIBLE WITH CONDITIONS"
        else:
            verdict = "FEASIBLE"
        out.append({"integration": name, "trigger": integ.get("trigger") or "-", "tier": tier,
                    "status": (comps.get(name) or {}).get("status", "-"), "verdict": verdict,
                    "effort": size_of(len(flat), tier, len(conditions)), "steps": len(flat),
                    "constructs": rows, "connectivity": conns, "conditions": conditions,
                    "blockers": [{"id": g["id"], "category": g["category"], "finding": g["finding"]} for g in blockers],
                    "redesign": [g["id"] for g in redesign], "not_feasible": [g["id"] for g in notfeasible]})
    last = (REF / ".last-sync").read_text(encoding="utf-8").strip().splitlines() if (REF / ".last-sync").exists() else []
    return {"plan_key": key, "source_platform": ir.get("source_platform"), "source_id": ir.get("source_id"),
            "references": last, "complexity": dims, "integrations": out}


def render(r: dict) -> str:
    c = lambda s: str(s).replace("|", "/").replace("\n", " ")
    L = [f"# Feasibility study - {r['plan_key']}", "",
         f"Source: **{r['source_platform']}** `{r['source_id']}`. Checked against the Boomi reference material "
         f"in `references/` ({'; '.join(r['references'][1:]) or 'not synced'}; synced {r['references'][0] if r['references'] else '-'}).", "",
         "| Integration | Trigger | Complexity | Verdict | Blockers | Conditions | Effort (indicative) |",
         "|---|---|---|---|---|---|---|"]
    for i in r["integrations"]:
        L.append(f"| {i['integration']} | {c(i['trigger'])} | {i['tier']} | **{i['verdict']}** | {len(i['blockers'])} | "
                 f"{len(i['conditions'])} | {i['effort']} |")
    counts = {}
    for i in r["integrations"]:
        counts[i["verdict"]] = counts.get(i["verdict"], 0) + 1
    L += ["", "Summary: " + ", ".join(f"{v} {k}" for k, v in counts.items()), "",
          "Effort is an indicative T-shirt size from step count, complexity tier and the number of conditions; "
          "it is not an estimate.", ""]
    if r["complexity"]:
        L += ["## Complexity dimensions", "", "| Dimension | Tier | Reason |", "|---|---|---|"]
        L += [f"| {k} | {v.get('tier')} | {c(v.get('reason'))} |" for k, v in r["complexity"].items()]
        L.append("")
    for i in r["integrations"]:
        L += [f"## {i['integration']} - {i['verdict']}", "",
              f"Trigger: {c(i['trigger'])}. Steps: {i['steps']}. Readiness: {i['status']}. Effort: {i['effort']}.", ""]
        if i["blockers"]:
            L += ["**Blockers**", "", "| Gap | Category | What's missing |", "|---|---|---|"]
            L += [f"| {g['id']} | {g['category']} | {c(g['finding'])} |" for g in i["blockers"]]
            L.append("")
        if i["conditions"]:
            L += ["**Conditions and risks**", ""] + [f"- {c(x)}" for x in i["conditions"]] + [""]
        L += ["**Constructs**", "", "| Source step | Kind | Proposed Boomi target | Boomi capability | Reference | Status |",
              "|---|---|---|---|---|---|"]
        for s in i["constructs"]:
            refs = ", ".join(f"[{Path(x).stem}](../../../references/{x})" for x in s["references"]) or "-"
            L.append(f"| {c(s['step'])} | {s['kind']} | {c(s['boomi'])} | {s['capability']} | {refs} | {s['status']} |")
        if i["connectivity"]:
            L += ["", "**Connectivity**", "", "| Endpoint | Direction | Protocol | Reference | Note |", "|---|---|---|---|---|"]
            for x in i["connectivity"]:
                refs = ", ".join(Path(y).stem for y in x["references"]) or "-"
                L.append(f"| {c(x['endpoint'])} | {x['direction']} | {x['protocol']} | {refs} | {c(x['note']) or '-'} |")
        if i["redesign"]:
            L += ["", f"Redesign needed ({', '.join(i['redesign'])}): {TRANSACTION_NOTE}."]
        L.append("")
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--flow-name", required=True)
    ap.add_argument("--integration", action="append")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        r = assess(a.flow_name, a.integration)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    d = common.plan_dir(a.flow_name)
    (d / "feasibility-report.json").write_text(json.dumps(r, indent=2), encoding="utf-8")
    (d / "feasibility-report.md").write_text(render(r), encoding="utf-8")
    common.log_activity("feasibility_report", {"plan_key": a.flow_name, "integrations": len(r["integrations"])})
    if a.json:
        print(json.dumps(r, indent=2))
    else:
        for i in r["integrations"]:
            print(f"{i['integration']:<32} {i['verdict']:<30} blockers {len(i['blockers'])}  conditions {len(i['conditions'])}  effort {i['effort']}")
        print(f"Written: {(d / 'feasibility-report.md').relative_to(common.REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
