"""
build_readiness.py — decides, per integration, whether a COMPLETE production process can be
built, and lists every gap. Nothing is turned into a skeleton process.

Rule (architect-approved):
  BLOCKER     -> the integration is NOT built; the gap is reported for the architect.
                 Core logic unknown: trigger, source/target system, input/output data
                 contract, the business logic of a step (ambiguous/unknown activity, mapping
                 rules missing), a called service/process that isn't available, unreachable
                 or unbounded-recursive flows, unreadable/missing source.
  PLACEHOLDER -> built, value tracked as <PLACEHOLDER_*>: connection properties,
                 credentials, endpoints, environment values, process-property values.
  REVIEW      -> built, but the architect must check it at APPROVE PLAN (custom code that
                 IS present in the source and will be translated, PDF-reconstructed text, ...).
  INFO        -> informational (defaults applied, e.g. standard error handling).
  PLACEHOLDER_PROCESS
              -> a BLOCKER the architect explicitly overrode with
                 `MODIFY PLAN: <gap> placeholder [passthrough]`: the integration IS built, and the
                 missing logic is a named, tracked PLACEHOLDER_<Subject>_<gap> subprocess at the
                 step's position (scripts/placeholder_process.py). By default it raises an
                 Exception, so the gap fails loudly through the standard error path; `passthrough`
                 passes documents through unchanged. Never applied by default. Deployment to PROD
                 is refused while any placeholder process remains.

A blocker on a Common_ subprocess blocks every integration that uses it. Gaps that can't be
attributed to one integration are PROJECT gaps.

/migration-plan does not ask about gaps one by one. It runs `apply-defaults`, which:
  - applies the standard handling to every REVIEW item (DEFAULT_HANDLING) and accepts it;
  - applies every project-wide gap to all integrations (the safe default; a project-wide
    BLOCKER therefore holds every integration until it is resolved or narrowed);
  - leaves BLOCKERs as they are: missing logic is never defaulted.
The architect then either supplies the information (`resolve`) or, to build the rest of the
pipeline now, overrides a blocker with a placeholder process (`placeholder`).
Each of these is listed as a consideration in the plan. The architect changes them with
MODIFY PLAN, which calls `resolve` (supply the information / override the handling) or
`attribute` (say which integrations a project-wide gap really concerns).
/migrate builds only integrations whose status is BUILDABLE (or REVIEW accepted in the plan).

Usage:
  python scripts/build_readiness.py assess  --flow-name N          # writes MigrationPlan/readiness.json
  python scripts/build_readiness.py resolve --flow-name N --gap G3 --answer "CRM = Salesforce REST API"
  python scripts/build_readiness.py accept  --flow-name N --integration MAIN_X   # accept one integration's REVIEW items
  python scripts/build_readiness.py apply-defaults --flow-name N                 # standard handling for REVIEW + project gaps
  python scripts/build_readiness.py attribute --flow-name N --gap G3 --integration MAIN_A [--integration MAIN_B]
  python scripts/build_readiness.py placeholder --flow-name N --gap G3 [--mode fail|passthrough]   # or --gap all
  python scripts/build_readiness.py clear   --flow-name N --gap G3      # undo a resolution / placeholder override
  python scripts/build_readiness.py show    --flow-name N
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import boomi_common as common
import common_ir as ir_mod

# Ordered: first match wins. (severity, category, regex on the lower-cased finding)
RULES: list[tuple[str, str, str]] = [
    ("REVIEW", "shared-state", r"shared variable|job variable|process context activity"),
    ("REVIEW", "async-call", r"is spawned \(asynchronous\)"),
    ("INFO", "default-applied", r"standard basic error handling pattern is applied|/unittest derives them"),
    ("REVIEW", "builtin-service", r"built-in service"),
    ("REVIEW", "unused-common", r"is not called by any integration"),
    ("REVIEW", "unreferenced-file", r"is in the folder but not referenced|used anyway; confirm"),
    ("REVIEW", "pdf-structure", r"pdf structure"),
    ("REVIEW", "health-endpoint", r"health/liveness endpoint"),
    ("REVIEW", "shared-candidate", r"proposed as shared subprocess"),
    ("PLACEHOLDER", "hardcoded-secret", r"hard-coded credential-like literals"),
    ("BLOCKER", "no-business-logic", r"reaches no recognisable i/o|no endpoints, scheduled jobs or message listeners"),
    ("BLOCKER", "contract-unknown", r"is not defined in this repository"),
    ("BLOCKER", "system-unknown", r"target system can't be named"),
    ("BLOCKER", "not-a-boomi-pattern", r"not a boomi pattern"),
    ("BLOCKER", "missing-mapping-file", r"refers to mapping file .* not in the folder"),
    ("BLOCKER", "unassigned-mapping", r"could not be assigned to an integration"),
    ("BLOCKER", "missing-source", r"no readable tdd|nothing to migrate|no \*\.process|no flow json|not found|could not be read|parse error|legacy \.xls"),
    ("BLOCKER", "trigger-unknown", r"trigger not specified|no trigger"),
    ("BLOCKER", "step-logic-unknown", r"ambiguous|not recognised|not recognized|unrecognised|does not specify|no process flow steps|no field-level mapping"),
    ("BLOCKER", "system-unknown", r"names no system|no resolvable process reference"),
    ("BLOCKER", "called-service-unavailable", r"not in this application|not defined in this application|not in this package|not in this project|not defined as a common subprocess"),
    ("BLOCKER", "unreachable-flow", r"not reachable from any integration entry point"),
    ("BLOCKER", "recursion", r"is recursive"),
    ("BLOCKER", "transaction-redesign", r"checkpoint|no direct equivalent"),
    ("BLOCKER", "contract-unknown", r"no schema/sample|profile fields will be placeholders|no 'data contracts' table"),
    ("REVIEW", "custom-code", r"java|javascript|js hook|script|requires manual algorithm review|port the core algorithm"),
    ("PLACEHOLDER", "connection-values", r"credential|endpoint|shared resource|connection .* placeholder|<placeholder_\*?>|global variables|process propert"),
    ("INFO", "connections-table", r"no 'systems and connections' table"),
]
STATUS_ORDER = {"BUILDABLE": 0, "REVIEW": 1, "BLOCKED": 2}

# Standard handling applied to REVIEW items by apply-defaults (shown as considerations in the plan).
DEFAULT_HANDLING = {
    "builtin-service": "Replaced by its native Boomi equivalent from the source guide's built-in table.",
    "unused-common": "Not built: no integration calls it. Listed for information only.",
    "unreferenced-file": "Ignored: no integration references it. Listed for information only.",
    "pdf-structure": "Built from the structure reconstructed from the PDF; the blueprint shows it for checking.",
    "health-endpoint": "Dropped: health and liveness are covered by Boomi runtime monitoring and API management.",
    "shared-candidate": "Built as a Common_ subprocess when 2+ integrations use it; otherwise folded into the MAIN_.",
    "shared-state": "Job variables become Dynamic Process Properties; engine-wide shared variables become a persisted Process Property, Document Cache or Cross Reference table, named in the blueprint.",
    "async-call": "Process Call with wait=false (fire and forget), as the source spawned it; the blueprint says so.",
    "custom-code": "Translated to connector operations, map functions or Groovy per the source guide; the translation is shown in the blueprint.",
    "unclassified": "Handled to the production standard; the blueprint states how.",
}


# Blockers a placeholder process cannot stand in for: there is no step to put it in.
NO_PLACEHOLDER = {
    "missing-source": "there is no source to build from: add the files (re-run /analyze)",
    "unreachable-flow": "the flow is not reachable from any entry point: confirm its entry point (MODIFY PLAN: <gap> entry ...) "
                        "or drop it as dead code (MODIFY PLAN: <gap> drop: dead code)",
}
PLACEHOLDER_MODES = ("fail", "passthrough")


def placeholder_name(g: dict) -> str:
    """PLACEHOLDER_<Subject>_<gap id>: the subject is the first quoted name in the finding
    (the missing process / activity type / mapper), else the gap category."""
    quoted = re.findall(r"'([^']+)'", g.get("finding", ""))
    subj = ""
    if quoted:
        last = [x for x in re.split(r"[./:\\ #]", quoted[0]) if x]
        subj = last[-1] if last else ""
    subj = subj or g.get("category", "Gap")
    subj = "".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", subj) if w)[:40] or "Gap"
    return f"PLACEHOLDER_{subj}_{g['id']}"


def _plan(flow: str) -> Path:
    return common.component_type_dir(flow, "plan")


def readiness_path(flow: str) -> Path:
    return _plan(flow) / "readiness.json"


def classify(text: str) -> tuple[str, str]:
    t = text.lower()
    for sev, cat, rx in RULES:
        if re.search(rx, t):
            return sev, cat
    return "REVIEW", "unclassified"


def _gap_id(text: str) -> str:
    return "G" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]


def _attribute(text: str, ir: ir_mod.IntegrationIR) -> list[str]:
    """Which components (MAIN_/Common_) a finding concerns. [] = project-wide."""
    cons = ir.consolidation or {}
    s2c: dict = cons.get("service_to_component", {})
    hits: set[str] = set()
    m = re.match(r"\s*\[([^\]]+)\]", text)  # TDD style "[Integration] ..."
    if m and m.group(1) in s2c:
        hits.add(s2c[m.group(1)])
    # Longest names first so "orders.create" doesn't also match "orders"
    for svc in sorted(s2c, key=len, reverse=True):
        comp = s2c[svc]
        if comp and comp != "(orphan)" and re.search(rf"(?<![\w.]){re.escape(svc)}(?![\w])", text):
            hits.add(comp)
    if not hits and len(cons.get("integrations", [])) <= 1:
        ints = cons.get("integrations", [])
        hits.add(ints[0]["process"] if ints else f"MAIN_{re.sub(r'[^A-Za-z0-9_]', '_', ir.source_id)}")
    return sorted(hits)


def assess(flow: str, ir: ir_mod.IntegrationIR | None = None) -> dict:
    ir_file = _plan(flow) / "source-ir.json"
    ir = ir or ir_mod.IntegrationIR.from_json(ir_file)
    prev = json.loads(readiness_path(flow).read_text(encoding="utf-8")) if readiness_path(flow).exists() else {}
    resolutions = prev.get("resolutions", {})
    accepted = set(prev.get("accepted_review", []))
    default_handling = prev.get("default_handling", {})
    attributions = prev.get("attributions", {})
    overrides = prev.get("placeholder_overrides", {})
    scope_all = bool(prev.get("project_scope_all"))
    cons = ir.consolidation or {}

    comps: dict[str, dict] = {}
    for i in cons.get("integrations", []) or [{"process": f"MAIN_{re.sub(r'[^A-Za-z0-9_]', '_', ir.source_id)}"}]:
        comps[i["process"]] = {"kind": "integration", "uses": list(i.get("calls_shared", [])), "gaps": []}
    for sp in cons.get("shared_subprocesses", []):
        comps[sp["process"]] = {"kind": "common", "uses": list(sp.get("calls_shared", [])), "used_by": sp.get("used_by", []), "gaps": []}

    gaps, project_gaps = [], []
    for q in dict.fromkeys(ir.unresolved_questions):  # de-duplicate, keep order
        sev, cat = classify(q)
        gid = _gap_id(q)
        g = {"id": gid, "severity": sev, "category": cat, "finding": q, "components": _attribute(q, ir)}
        if gid in attributions:
            g["components"], g["scope"] = list(attributions[gid]), "attributed"
        elif not g["components"] and scope_all and sev in ("BLOCKER", "REVIEW"):
            g["components"] = [c for c, v in comps.items() if v["kind"] == "integration"]
            g["scope"] = "project (applied to all integrations by default)"
        if gid in default_handling and gid not in resolutions:
            g["default_handling"] = default_handling[gid]
        if gid in resolutions:
            g["resolution"] = resolutions[gid]
            if sev == "BLOCKER":
                g["severity"] = "RESOLVED"
        elif gid in overrides and sev == "BLOCKER":
            g["severity"] = "PLACEHOLDER_PROCESS"
            g["placeholder_process"] = overrides[gid]["process"]
            g["placeholder_mode"] = overrides[gid]["mode"]
            g["resolution"] = (f"Placeholder process {overrides[gid]['process']} "
                               f"({'raises an error until replaced' if overrides[gid]['mode'] == 'fail' else 'passes documents through unchanged'})")
        gaps.append(g)
        if not g["components"] or g.get("scope", "").startswith("project"):
            project_gaps.append(gid)
        for c in g["components"]:
            comps.setdefault(c, {"kind": "integration" if c.startswith("MAIN_") else "common", "uses": [], "gaps": []})["gaps"].append(gid)

    by_id = {g["id"]: g for g in gaps}

    def own_status(c: str) -> str:
        sevs = {by_id[x]["severity"] for x in comps[c]["gaps"]}
        if "BLOCKER" in sevs:
            return "BLOCKED"
        if "REVIEW" in sevs and c not in accepted:
            return "REVIEW"
        return "BUILDABLE"

    def status(c: str, seen: frozenset = frozenset()) -> str:
        st = own_status(c)
        for u in comps[c].get("uses", []):
            if u in comps and u not in seen:
                us = status(u, seen | {c})
                if STATUS_ORDER[us] > STATUS_ORDER[st]:
                    st = us
        return st

    proj_open = [g for g in project_gaps if by_id[g]["severity"] in ("BLOCKER", "REVIEW") and not by_id[g]["components"]]
    result_components = {}
    for c in comps:
        st = status(c)
        if proj_open and st == "BUILDABLE" and c not in accepted:
            st = "REVIEW"
        inherited = sorted({u for u in comps[c].get("uses", []) if u in comps and status(u) == "BLOCKED"})
        result_components[c] = {
            "kind": comps[c]["kind"], "status": st, "gaps": comps[c]["gaps"],
            "blocked_by_dependency": inherited, "uses": comps[c].get("uses", []),
            "placeholder_processes": sorted(by_id[x]["placeholder_process"] for x in comps[c]["gaps"]
                                            if by_id[x]["severity"] == "PLACEHOLDER_PROCESS"),
        }

    out = {
        "flow_name": flow,
        "rule": "BLOCKER = core logic unknown (not built); PLACEHOLDER = connection/credential/environment value; "
                "PLACEHOLDER_PROCESS = blocker the architect overrode: built around a tracked placeholder subprocess",
        "components": result_components,
        "gaps": gaps,
        "project_gaps": project_gaps,
        "resolutions": resolutions,
        "accepted_review": sorted(accepted),
        "default_handling": default_handling,
        "attributions": attributions,
        "placeholder_overrides": overrides,
        "placeholder_processes": [
            {"gap": g["id"], "process": g["placeholder_process"], "mode": g["placeholder_mode"],
             "category": g["category"], "components": g["components"], "finding": g["finding"]}
            for g in gaps if g["severity"] == "PLACEHOLDER_PROCESS"],
        "project_scope_all": scope_all,
        "buildable": sorted(c for c, v in result_components.items() if v["status"] == "BUILDABLE"),
        "blocked": sorted(c for c, v in result_components.items() if v["status"] == "BLOCKED"),
        "review": sorted(c for c, v in result_components.items() if v["status"] == "REVIEW"),
    }
    readiness_path(flow).write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def load(flow: str) -> dict:
    p = readiness_path(flow)
    if not p.exists():
        raise FileNotFoundError(f"{p} not found — run /analyze (build_readiness.py assess) first.")
    return json.loads(p.read_text(encoding="utf-8"))


def resolve(flow: str, gap_id: str, answer: str) -> dict:
    d = load(flow)
    if gap_id not in {g["id"] for g in d["gaps"]}:
        raise KeyError(f"unknown gap id {gap_id}")
    if not answer.strip():
        raise ValueError("an answer is required — BLOCKERs are resolved only with the architect's information")
    d["resolutions"][gap_id] = answer.strip()
    d.get("placeholder_overrides", {}).pop(gap_id, None)   # real information supersedes a placeholder
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def placeholder(flow: str, gap_id: str, mode: str = "fail") -> dict:
    """Architect override (MODIFY PLAN: <gap> placeholder [passthrough]): build the integration
    with a named placeholder subprocess in place of the missing logic instead of blocking it.
    gap_id may be 'all' for every open BLOCKER that a placeholder can stand in for."""
    if mode not in PLACEHOLDER_MODES:
        raise ValueError(f"mode must be one of {', '.join(PLACEHOLDER_MODES)}")
    d = assess(flow)
    by_id = {g["id"]: g for g in d["gaps"]}
    if gap_id.lower() == "all":
        targets = [g for g in d["gaps"] if g["severity"] in ("BLOCKER", "PLACEHOLDER_PROCESS") and g["category"] not in NO_PLACEHOLDER]
        if not targets:
            raise ValueError("no open blockers that a placeholder process can stand in for")
    else:
        if gap_id not in by_id:
            raise KeyError(f"unknown gap id {gap_id}")
        g = by_id[gap_id]
        if g["severity"] not in ("BLOCKER", "PLACEHOLDER_PROCESS"):
            raise ValueError(f"{gap_id} is {g['severity']}, not a BLOCKER — only blockers take a placeholder process")
        if g["category"] in NO_PLACEHOLDER:
            raise ValueError(f"{gap_id} ({g['category']}) can't take a placeholder process: {NO_PLACEHOLDER[g['category']]}")
        targets = [g]
    d = load(flow)
    ov = d.setdefault("placeholder_overrides", {})
    for g in targets:
        ov[g["id"]] = {"mode": mode, "process": placeholder_name(g)}
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def clear(flow: str, gap_id: str) -> dict:
    """Undo MODIFY PLAN on a gap: drop its resolution or placeholder override (back to BLOCKER/REVIEW)."""
    d = load(flow)
    if gap_id not in {g["id"] for g in d["gaps"]}:
        raise KeyError(f"unknown gap id {gap_id}")
    d.get("resolutions", {}).pop(gap_id, None)
    d.get("placeholder_overrides", {}).pop(gap_id, None)
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def accept(flow: str, component: str) -> dict:
    d = load(flow)
    if component not in d["components"]:
        raise KeyError(component)
    if d["components"][component]["status"] == "BLOCKED":
        raise ValueError(f"{component} is BLOCKED — resolve its blockers; blocked components cannot be accepted")
    d["accepted_review"] = sorted(set(d["accepted_review"]) | {component})
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def apply_defaults(flow: str) -> dict:
    """Standard handling instead of questions: REVIEW items get DEFAULT_HANDLING and are
    accepted, project-wide gaps apply to every integration. BLOCKERs are untouched."""
    d = load(flow)
    d["project_scope_all"] = True
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    d = assess(flow)
    d["default_handling"] = {
        g["id"]: DEFAULT_HANDLING.get(g["category"], DEFAULT_HANDLING["unclassified"])
        for g in d["gaps"] if g["severity"] == "REVIEW" and g["id"] not in d["resolutions"]}
    d["accepted_review"] = sorted(set(d["accepted_review"])
                                  | {c for c, v in d["components"].items() if v["status"] == "REVIEW"})
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def attribute(flow: str, gap_id: str, components: list[str]) -> dict:
    d = load(flow)
    if gap_id not in {g["id"] for g in d["gaps"]}:
        raise KeyError(f"unknown gap id {gap_id}")
    unknown = [c for c in components if c not in d["components"]]
    if unknown:
        raise KeyError(f"unknown component(s): {', '.join(unknown)}")
    d.setdefault("attributions", {})[gap_id] = sorted(set(components))
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def render_md(d: dict) -> str:
    gaps = {g["id"]: g for g in d["gaps"]}
    lines = [f"# Gap Report — {d['flow_name']}", "",
             "Every gap found in the source. **BLOCKER** = core logic unknown: that integration is not built "
             "(no skeleton processes) until the architect supplies the information. **PLACEHOLDER** = connection, "
             "credential or environment value: built and tracked as `<PLACEHOLDER_*>`. **REVIEW** = built after the "
             "standard handling (shown in the plan's considerations) or the architect's MODIFY PLAN override. "
             "**PLACEHOLDER_PROCESS** = a blocker the architect overrode with `MODIFY PLAN: <gap> placeholder`: the "
             "integration is built around a named placeholder subprocess that must be replaced before PROD.", "",
             "## Build readiness", "", "| Component | Kind | Status | Gaps | Blocked by dependency |", "|---|---|---|---|---|"]
    for c, v in sorted(d["components"].items(), key=lambda kv: (STATUS_ORDER[kv[1]["status"]] * -1, kv[0])):
        lines.append(f"| {c} | {v['kind']} | **{v['status']}** | {', '.join(v['gaps']) or '-'} | {', '.join(v['blocked_by_dependency']) or '-'} |")
    lines += ["", "## Gaps", "", "| Id | Severity | Category | Applies to | Finding | Resolution |", "|---|---|---|---|---|---|"]
    order = {"BLOCKER": 0, "PLACEHOLDER_PROCESS": 1, "REVIEW": 2, "PLACEHOLDER": 3, "RESOLVED": 4, "INFO": 5}
    for g in sorted(d["gaps"], key=lambda g: (order.get(g["severity"], 9), g["id"])):
        lines.append(f"| {g['id']} | {g['severity']} | {g['category']} | {', '.join(g['components']) or '**project**'} | "
                     f"{g['finding'].replace('|', '/')} | {(g.get('resolution') or g.get('default_handling', '')).replace('|', '/') or '-'} |")
    if not d["gaps"]:
        lines.append("| - | - | - | - | No gaps found | - |")
    if d.get("placeholder_processes"):
        lines += ["", "## Placeholder processes (architect override)", "",
                  "| Process | Gap | Behaviour | Used by | Stands in for |", "|---|---|---|---|---|"]
        for p in d["placeholder_processes"]:
            lines.append(f"| {p['process']} | {p['gap']} | {'raises an error' if p['mode'] == 'fail' else 'passes documents through'} | "
                         f"{', '.join(p['components']) or 'project'} | {p['finding'].replace('|', '/')} |")
        lines += ["", "Replace each one with the real logic (`MODIFY PLAN: <gap> <the missing information>`, then "
                  "`/migrate`). `/deploy` refuses PROD while any placeholder process remains."]
    if any(gaps[g]["severity"] in ("BLOCKER", "REVIEW") for g in d["project_gaps"]):
        lines += ["", "Project-wide gaps (no single integration) put every integration in REVIEW until "
                  "`/migration-plan` applies the defaults (they then apply to all integrations)."]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("assess", "show"):
        sub.add_parser(c).add_argument("--flow-name", required=True)
    r = sub.add_parser("resolve"); r.add_argument("--flow-name", required=True); r.add_argument("--gap", required=True); r.add_argument("--answer", required=True)
    a_ = sub.add_parser("accept"); a_.add_argument("--flow-name", required=True); a_.add_argument("--integration", required=True)
    sub.add_parser("apply-defaults").add_argument("--flow-name", required=True)
    at = sub.add_parser("attribute"); at.add_argument("--flow-name", required=True); at.add_argument("--gap", required=True)
    at.add_argument("--integration", action="append", required=True)
    ph = sub.add_parser("placeholder"); ph.add_argument("--flow-name", required=True); ph.add_argument("--gap", required=True, help="gap id or 'all'")
    ph.add_argument("--mode", choices=PLACEHOLDER_MODES, default="fail")
    cl = sub.add_parser("clear"); cl.add_argument("--flow-name", required=True); cl.add_argument("--gap", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "assess":
            d = assess(a.flow_name)
        elif a.cmd == "resolve":
            d = resolve(a.flow_name, a.gap, a.answer)
        elif a.cmd == "accept":
            d = accept(a.flow_name, a.integration)
        elif a.cmd == "apply-defaults":
            d = apply_defaults(a.flow_name)
        elif a.cmd == "attribute":
            d = attribute(a.flow_name, a.gap, a.integration)
        elif a.cmd == "placeholder":
            d = placeholder(a.flow_name, a.gap, a.mode)
        elif a.cmd == "clear":
            d = clear(a.flow_name, a.gap)
        else:
            d = load(a.flow_name)
    except (KeyError, ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    md = render_md(d)
    (_plan(a.flow_name) / "gap-report.md").write_text(md, encoding="utf-8")
    print(f"BUILDABLE: {', '.join(d['buildable']) or '-'}")
    print(f"REVIEW:    {', '.join(d['review']) or '-'}")
    print(f"BLOCKED:   {', '.join(d['blocked']) or '-'}")
    if d.get("placeholder_processes"):
        print(f"PLACEHOLDER PROCESSES: {', '.join(p['process'] for p in d['placeholder_processes'])}")
    print(f"Gap report: {_plan(a.flow_name) / 'gap-report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
