"""
build_readiness.py — decides, per integration, whether a production process can be built,
and lists every gap.

Rule (architect-approved):
  LOOKUP      -> a gap about a well-known application (Salesforce, SAP, ServiceNow, ...; see
                 known_apps.py). Before it can count as a blocker, /analyze looks the detail up
                 in the local Boomi references and the vendor's / Boomi's official documentation
                 on the web and records the result (`lookup`). Found -> RESOLVED, with the
                 official source. Not found -> it is a BLOCKER like any other. While a lookup is
                 pending the component's status is LOOKUP and the plan can't be approved.
  BLOCKER     -> missing logic: source/target system, input/output data contract, the business
                 logic of a step (ambiguous/unknown activity, mapping rules missing), a called
                 service/process that isn't available, unreachable or unbounded-recursive flows,
                 unreadable/missing source. A blocker no longer stops the build by itself:
                   - while the integration's unknown logic is at most the threshold (C22, default
                     50% of its steps), each blocker is built AUTOMATICALLY as a placeholder
                     process (PLACEHOLDER_PROCESS, auto) with a note, and the rest is built;
                   - when MOST of its logic is unknown (above the threshold), or there is nothing
                     to put a placeholder in (missing source, unreachable flow, no business
                     logic), the integration stays BLOCKED and is not built.
                 The architect can still keep a gap blocking (`keep-blocked`, MODIFY PLAN: <gap>
                 block) or force a placeholder on a mostly-unknown integration (`placeholder`).
  PLACEHOLDER -> built, value tracked as <PLACEHOLDER_*>: connection properties,
                 credentials, endpoints, environment values, process-property values.
  REVIEW      -> built, but the architect must check it at APPROVE PLAN (custom code that
                 IS present in the source and will be translated, PDF-reconstructed text, ...).
  INFO        -> informational (defaults applied, e.g. standard error handling).
  PLACEHOLDER_PROCESS
              -> a BLOCKER built as a named, tracked PLACEHOLDER_<Subject>_<gap> subprocess at the
                 step's position (scripts/placeholder_process.py), automatically (auto=true, see
                 above) or because the architect asked (`MODIFY PLAN: <gap> placeholder
                 [passthrough]`). By default it raises an Exception, so the gap fails loudly
                 through the standard error path; `passthrough` passes documents through
                 unchanged. Deployment to PROD is refused while any placeholder process remains.

A blocker on a Common_ subprocess blocks every integration that uses it. Gaps that can't be
attributed to one integration are PROJECT gaps.

/migration-plan does not ask about gaps one by one. It runs `apply-defaults`, which:
  - applies the standard handling to every REVIEW item (DEFAULT_HANDLING) and accepts it;
  - applies every project-wide gap to all integrations (the safe default; a project-wide
    BLOCKER therefore holds every integration until it is resolved or narrowed);
  - leaves BLOCKERs to the rule above: missing logic is never guessed; it is either a tracked
    placeholder process or, when most of an integration is unknown, a blocked integration.
The architect then supplies the information (`resolve`), keeps a gap blocking
(`keep-blocked`), changes the threshold (`threshold`) or forces a placeholder (`placeholder`).
Each of these is listed as a consideration in the plan. The architect changes them with
MODIFY PLAN, which calls `resolve` (supply the information / override the handling) or
`attribute` (say which integrations a project-wide gap really concerns).
/migrate builds only integrations whose status is BUILDABLE (or REVIEW accepted in the plan),
placeholder processes included.

Usage:
  python scripts/build_readiness.py assess  --flow-name N          # writes MigrationPlan/readiness.json
  python scripts/build_readiness.py resolve --flow-name N --gap G3 --answer "CRM = Salesforce REST API"
  python scripts/build_readiness.py accept  --flow-name N --integration MAIN_X   # accept one integration's REVIEW items
  python scripts/build_readiness.py apply-defaults --flow-name N                 # standard handling for REVIEW + project gaps
  python scripts/build_readiness.py attribute --flow-name N --gap G3 --integration MAIN_A [--integration MAIN_B]
  python scripts/build_readiness.py placeholder --flow-name N --gap G3 [--mode fail|passthrough]   # or --gap all
  python scripts/build_readiness.py clear   --flow-name N --gap G3      # undo a resolution / placeholder / keep-blocked
  python scripts/build_readiness.py lookups --flow-name N               # gaps waiting for a documentation lookup
  python scripts/build_readiness.py lookup  --flow-name N --gap G3 --found "Account: Id, Name, ..." --source https://developer.salesforce.com/...
  python scripts/build_readiness.py lookup  --flow-name N --gap G3 --not-found --searched "query 1; query 2"
  python scripts/build_readiness.py keep-blocked --flow-name N --gap G3   # don't build a placeholder for this gap
  python scripts/build_readiness.py threshold    --flow-name N --percent 50  # block above this share of unknown logic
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
import known_apps

# Ordered: first match wins. (severity, category, regex on the lower-cased finding)
RULES: list[tuple[str, str, str]] = [
    ("INFO", "missing-dependency", r"requires package\(s\) .* which are not in the source folder"),
    ("REVIEW", "schedule-registrar", r"only registers scheduled tasks"),
    ("REVIEW", "handler-candidate", r"looks like the project's common (error|audit) handler"),
    ("REVIEW", "shared-state", r"shared variable|job variable|process context activity"),
    ("REVIEW", "async-call", r"is spawned \(asynchronous\)"),
    ("INFO", "default-applied", r"standard basic error handling pattern is applied|/unittest derives them"),
    ("REVIEW", "builtin-service", r"built-in service"),
    ("REVIEW", "unused-common", r"(is|are) not called by any integration"),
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
    ("REVIEW", "trigger-unknown", r"trigger not specified|no trigger"),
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
STATUS_ORDER = {"BUILDABLE": 0, "REVIEW": 1, "LOOKUP": 2, "BLOCKED": 3}
DEFAULT_UNKNOWN_THRESHOLD = 0.5   # C22: block an integration when MORE than this share of its logic is unknown
# Gaps that make the whole integration unknown (share = 100%).
WHOLE_FLOW = {"missing-source", "no-business-logic"}

# Standard handling applied to REVIEW items by apply-defaults (shown as considerations in the plan).
DEFAULT_HANDLING = {
    "builtin-service": "Replaced by its native Boomi equivalent from the source guide's built-in table.",
    "unused-common": "Not built: no integration calls it. Listed for information only.",
    "schedule-registrar": "Not built: the Boomi process schedule of each scheduled process replaces it (/deploy, ProcessSchedules API).",
    "handler-candidate": "Calls to it go to the common handler slot (Process Route, C03 / C04); with no handler configured, the "
                         "[PLACEHOLDER] handler slot stands in. Its own logic is not rebuilt per integration.",
    "unreferenced-file": "Ignored: no integration references it. Listed for information only.",
    "pdf-structure": "Built from the structure reconstructed from the PDF; the blueprint shows it for checking.",
    "health-endpoint": "Dropped: health and liveness are covered by Boomi runtime monitoring and API management.",
    "shared-candidate": "Built as a Common_ subprocess when 2+ integrations use it; otherwise folded into the MAIN_.",
    "shared-state": "Job variables become Dynamic Process Properties; engine-wide shared variables become a persisted Process Property, Document Cache or Cross Reference table, named in the blueprint.",
    "async-call": "Process Call with wait=false (fire and forget), as the source spawned it; the blueprint says so.",
    "custom-code": "Translated to connector operations, map functions or Groovy per the source guide; the translation is shown in the blueprint.",
    "trigger-unknown": "MAIN_ is built with its Passthrough start and no LISTENER_ or schedule; it runs once the trigger is supplied "
                       "(MODIFY PLAN: <gap> trigger: ...). /deploy deploys no listener or schedule for it.",
    "unclassified": "Handled to the production standard; the blueprint states how.",
}


# Blockers a placeholder process cannot stand in for: there is no step to put it in.
NO_PLACEHOLDER = {
    "missing-source": "there is no source to build from: add the files (re-run /analyze)",
    "unreachable-flow": "the flow is not reachable from any entry point: confirm its entry point (MODIFY PLAN: <gap> entry ...) "
                        "or drop it as dead code (MODIFY PLAN: <gap> drop: dead code)",
    "no-business-logic": "nothing was found to build: point to the logic (MODIFY PLAN: <gap> <where it is>) or drop it",
}
PLACEHOLDER_MODES = ("fail", "passthrough")
# Automatic placeholders raise an error (the gap fails loudly), except where the source step is
# a marker the flow runs through: a checkpoint's recovery is redesigned, the data flow is known.
AUTO_MODE = {"transaction-redesign": "passthrough"}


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


def _step_counts(ir: ir_mod.IntegrationIR, comps: dict) -> dict[str, int]:
    """Source steps per component (MAIN_ / Common_): the denominator of the unknown-logic share."""
    s2c = (ir.consolidation or {}).get("service_to_component", {})
    counts: dict[str, int] = {}
    for st in ir.steps:
        cfg = st.config or {}
        comp = cfg.get("boomi_component") or s2c.get(cfg.get("source_service", "")) or ""
        if not comp:
            hits = _attribute(f"{st.id} {st.source_locator or ''}", ir)
            comp = hits[0] if len(hits) == 1 else ""
        if comp in comps:
            counts[comp] = counts.get(comp, 0) + 1
    return counts


def assess(flow: str, ir: ir_mod.IntegrationIR | None = None) -> dict:
    ir_file = _plan(flow) / "source-ir.json"
    ir = ir or ir_mod.IntegrationIR.from_json(ir_file)
    prev = json.loads(readiness_path(flow).read_text(encoding="utf-8")) if readiness_path(flow).exists() else {}
    resolutions = prev.get("resolutions", {})
    accepted = set(prev.get("accepted_review", []))
    default_handling = prev.get("default_handling", {})
    attributions = prev.get("attributions", {})
    overrides = prev.get("placeholder_overrides", {})
    lookups = prev.get("lookups", {})
    kept_blocked = set(prev.get("kept_blocked", []))
    threshold = float(prev.get("unknown_threshold", DEFAULT_UNKNOWN_THRESHOLD))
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
        plan = known_apps.lookup_plan(q, cat) if sev == "BLOCKER" else None
        if plan:
            rec = lookups.get(gid, {})
            g["lookup"] = {**plan, "status": rec.get("status", "pending")}
            if rec:
                g["lookup"].update({k: rec[k] for k in ("info", "sources", "searched", "recorded") if k in rec})
        if gid in resolutions:
            g["resolution"] = resolutions[gid]
            if sev == "BLOCKER":
                g["severity"] = "RESOLVED"
        elif sev == "BLOCKER" and plan and g["lookup"]["status"] == "found":
            g["severity"] = "RESOLVED"
            g["resolution"] = (f"From official documentation: {g['lookup']['info']} "
                               f"(source: {', '.join(g['lookup'].get('sources', []))})")
        elif sev == "BLOCKER" and plan and g["lookup"]["status"] == "pending":
            g["severity"] = "LOOKUP"
        elif gid in overrides and sev == "BLOCKER":
            g["severity"] = "PLACEHOLDER_PROCESS"
            g["placeholder_process"] = overrides[gid]["process"]
            g["placeholder_mode"] = overrides[gid]["mode"]
            g["placeholder_auto"] = False
            g["resolution"] = (f"Placeholder process {overrides[gid]['process']} "
                               f"({'raises an error until replaced' if overrides[gid]['mode'] == 'fail' else 'passes documents through unchanged'})")
        gaps.append(g)
        if not g["components"] or g.get("scope", "").startswith("project"):
            project_gaps.append(gid)
        for c in g["components"]:
            comps.setdefault(c, {"kind": "integration" if c.startswith("MAIN_") else "common", "uses": [], "gaps": []})["gaps"].append(gid)

    by_id = {g["id"]: g for g in gaps}

    # Unknown-logic share per component: each open logic gap stands for one unknown step;
    # a whole-flow gap makes it all unknown. Explicit placeholder overrides still count
    # (the logic is still unknown); they just aren't held back by the share.
    steps = _step_counts(ir, comps)
    share: dict[str, dict] = {}
    for c, v in comps.items():
        open_logic = [by_id[x] for x in v["gaps"] if by_id[x]["severity"] in ("BLOCKER", "LOOKUP", "PLACEHOLDER_PROCESS")]
        total = steps.get(c, 0)
        whole = any(gx["category"] in WHOLE_FLOW for gx in open_logic)
        unknown = total if whole else len(open_logic)
        ratio = 1.0 if (whole or (open_logic and not total)) else (min(1.0, unknown / total) if total else 0.0)
        share[c] = {"steps": total, "unknown": unknown if total else len(open_logic), "ratio": round(ratio, 2),
                    "mostly_unknown": bool(open_logic) and ratio > threshold}

    # Blockers become placeholder processes automatically unless most of the logic is unknown.
    for g in gaps:
        if g["severity"] != "BLOCKER":
            continue
        if g["category"] in NO_PLACEHOLDER:
            g["blocked_reason"] = NO_PLACEHOLDER[g["category"]]
            continue
        if g["id"] in kept_blocked:
            g["blocked_reason"] = "kept blocking by the architect (MODIFY PLAN: <gap> block)"
            continue
        if not g["components"]:
            g["blocked_reason"] = "project-wide: say which integrations it concerns, or run /migration-plan (apply-defaults)"
            continue
        majority = [c for c in g["components"] if share.get(c, {}).get("mostly_unknown")]
        minority = [c for c in g["components"] if c not in majority]
        if not minority:
            g["blocked_reason"] = "most of the logic is unknown in " + ", ".join(
                f"{c} ({share[c]['unknown']} of {share[c]['steps'] or '?'} steps)" for c in majority)
            continue
        name, mode = placeholder_name(g), AUTO_MODE.get(g["category"], "fail")
        g.update(severity="PLACEHOLDER_PROCESS", placeholder_process=name, placeholder_mode=mode, placeholder_auto=True,
                 resolution=f"Built automatically as placeholder process {name} "
                            f"({'raises an error' if mode == 'fail' else 'passes documents through'} until replaced); "
                            f"the rest of the integration is built. Note: {g['finding']}")
        if majority:
            g["blocked_for"] = majority

    def own_status(c: str) -> str:
        mine = [by_id[x] for x in comps[c]["gaps"]]
        sevs = {gx["severity"] for gx in mine}
        if "BLOCKER" in sevs or any(c in gx.get("blocked_for", []) for gx in mine):
            return "BLOCKED"
        if "LOOKUP" in sevs:
            return "LOOKUP"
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

    proj_open = [g for g in project_gaps if by_id[g]["severity"] in ("BLOCKER", "REVIEW", "LOOKUP") and not by_id[g]["components"]]
    result_components = {}
    for c in comps:
        st = status(c)
        if proj_open and st == "BUILDABLE" and c not in accepted:
            st = "REVIEW"
        inherited = sorted({u for u in comps[c].get("uses", []) if u in comps and status(u) == "BLOCKED"})
        result_components[c] = {
            "kind": comps[c]["kind"], "status": st, "gaps": comps[c]["gaps"],
            "blocked_by_dependency": inherited, "uses": comps[c].get("uses", []),
            "unknown_logic": share[c],
            "placeholder_processes": sorted(by_id[x]["placeholder_process"] for x in comps[c]["gaps"]
                                            if by_id[x]["severity"] == "PLACEHOLDER_PROCESS" and c not in by_id[x].get("blocked_for", [])),
        }

    out = {
        "flow_name": flow,
        "rule": "LOOKUP = gap about a well-known application, looked up in official documentation first; "
                "BLOCKER = logic unknown: built as a placeholder process unless most of the integration's logic is unknown "
                f"(above {int(threshold * 100)}%), then not built; PLACEHOLDER = connection/credential/environment value; "
                "PLACEHOLDER_PROCESS = built around a tracked placeholder subprocess (auto or architect override)",
        "unknown_threshold": threshold,
        "components": result_components,
        "gaps": gaps,
        "project_gaps": project_gaps,
        "resolutions": resolutions,
        "accepted_review": sorted(accepted),
        "default_handling": default_handling,
        "attributions": attributions,
        "placeholder_overrides": overrides,
        "kept_blocked": sorted(kept_blocked),
        "lookups": lookups,
        "pending_lookups": [g["id"] for g in gaps if g["severity"] == "LOOKUP"],
        "placeholder_processes": [
            {"gap": g["id"], "process": g["placeholder_process"], "mode": g["placeholder_mode"], "auto": g.get("placeholder_auto", False),
             "category": g["category"], "components": [c for c in g["components"] if c not in g.get("blocked_for", [])],
             "finding": g["finding"]}
            for g in gaps if g["severity"] == "PLACEHOLDER_PROCESS"],
        "project_scope_all": scope_all,
        "buildable": sorted(c for c, v in result_components.items() if v["status"] == "BUILDABLE"),
        "blocked": sorted(c for c, v in result_components.items() if v["status"] == "BLOCKED"),
        "review": sorted(c for c, v in result_components.items() if v["status"] == "REVIEW"),
        "lookup": sorted(c for c, v in result_components.items() if v["status"] == "LOOKUP"),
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
    d["kept_blocked"] = [x for x in d.get("kept_blocked", []) if x != gap_id]
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def placeholder(flow: str, gap_id: str, mode: str = "fail") -> dict:
    """Architect override (MODIFY PLAN: <gap> placeholder [passthrough]): build the integration
    with a named placeholder subprocess in place of the missing logic, also when most of its
    logic is unknown, or switch an automatic placeholder's mode. gap_id may be 'all' for every
    open BLOCKER that a placeholder can stand in for."""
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
        if g["severity"] == "LOOKUP":
            raise ValueError(f"{gap_id} is waiting for its documentation lookup (build_readiness.py lookups); record it first")
        if g["severity"] not in ("BLOCKER", "PLACEHOLDER_PROCESS"):
            raise ValueError(f"{gap_id} is {g['severity']}, not a BLOCKER — only blockers take a placeholder process")
        if g["category"] in NO_PLACEHOLDER:
            raise ValueError(f"{gap_id} ({g['category']}) can't take a placeholder process: {NO_PLACEHOLDER[g['category']]}")
        targets = [g]
    d = load(flow)
    ov = d.setdefault("placeholder_overrides", {})
    for g in targets:
        ov[g["id"]] = {"mode": mode, "process": placeholder_name(g)}
    kept = {g["id"] for g in targets}
    d["kept_blocked"] = [x for x in d.get("kept_blocked", []) if x not in kept]
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def clear(flow: str, gap_id: str) -> dict:
    """Undo MODIFY PLAN on a gap: drop its resolution, placeholder override or keep-blocked
    (back to the default rule)."""
    d = load(flow)
    if gap_id not in {g["id"] for g in d["gaps"]}:
        raise KeyError(f"unknown gap id {gap_id}")
    d.get("resolutions", {}).pop(gap_id, None)
    d.get("placeholder_overrides", {}).pop(gap_id, None)
    d["kept_blocked"] = [x for x in d.get("kept_blocked", []) if x != gap_id]
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def keep_blocked(flow: str, gap_id: str) -> dict:
    """MODIFY PLAN: <gap> block — don't build a placeholder process for this gap: its
    integration stays BLOCKED until the information is supplied."""
    d = load(flow)
    g = next((x for x in d["gaps"] if x["id"] == gap_id), None)
    if not g:
        raise KeyError(f"unknown gap id {gap_id}")
    if g["severity"] not in ("BLOCKER", "PLACEHOLDER_PROCESS", "LOOKUP"):
        raise ValueError(f"{gap_id} is {g['severity']}: only missing logic can be kept blocking")
    d.get("placeholder_overrides", {}).pop(gap_id, None)
    d["kept_blocked"] = sorted(set(d.get("kept_blocked", [])) | {gap_id})
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def set_threshold(flow: str, percent: float) -> dict:
    """C22: block an integration when more than this share of its logic is unknown."""
    if not 0 <= percent <= 100:
        raise ValueError("the threshold is a percentage, 0-100")
    d = load(flow)
    d["unknown_threshold"] = round(percent / 100, 3)
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def pending_lookups(flow: str) -> list[dict]:
    return [{"gap": g["id"], "finding": g["finding"], "components": g["components"], **g["lookup"]}
            for g in assess(flow)["gaps"] if g["severity"] == "LOOKUP"]


def record_lookup(flow: str, gap_id: str, found: bool, info: str = "", sources: list[str] | None = None,
                  searched: str = "") -> dict:
    """Record the documentation lookup for a known-application gap. Found needs the details and
    at least one official source (vendor or Boomi documentation, or a local Boomi reference);
    not found needs what was searched."""
    d = assess(flow)
    g = next((x for x in d["gaps"] if x["id"] == gap_id), None)
    if not g:
        raise KeyError(f"unknown gap id {gap_id}")
    if "lookup" not in g:
        raise ValueError(f"{gap_id} is not about a known application; supply the information with resolve")
    sources = [s.strip() for s in (sources or []) if s.strip()]
    bad = [s for s in sources if not known_apps.allowed_source(s, g["lookup"]["apps"])]
    if bad:
        raise ValueError("only official documentation counts (the vendor's documentation domains, Boomi's, or "
                         f"references/): not {', '.join(bad)}")
    from datetime import datetime, timezone
    rec = {"recorded": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if found:
        if not info.strip() or not sources:
            raise ValueError("a found lookup needs the details (--found) and at least one official --source")
        rec.update(status="found", info=info.strip(), sources=sources)
    else:
        if not searched.strip():
            raise ValueError("a not-found lookup needs --searched: the queries and pages that were checked")
        rec.update(status="not-found", searched=searched.strip(), sources=sources)
    d = load(flow)
    d.setdefault("lookups", {})[gap_id] = rec
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def reset_lookup(flow: str, gap_id: str) -> dict:
    d = load(flow)
    d.get("lookups", {}).pop(gap_id, None)
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def accept(flow: str, component: str) -> dict:
    d = load(flow)
    if component not in d["components"]:
        raise KeyError(component)
    if d["components"][component]["status"] in ("BLOCKED", "LOOKUP"):
        raise ValueError(f"{component} is {d['components'][component]['status']} — "
                         "record its documentation lookups / resolve its blockers first; it cannot be accepted")
    d["accepted_review"] = sorted(set(d["accepted_review"]) | {component})
    readiness_path(flow).write_text(json.dumps(d, indent=2), encoding="utf-8")
    return assess(flow)


def apply_defaults(flow: str) -> dict:
    """Standard handling instead of questions: REVIEW items get DEFAULT_HANDLING and are
    accepted, project-wide gaps apply to every integration. BLOCKERs follow the placeholder rule."""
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
    pct = int(round(d.get("unknown_threshold", DEFAULT_UNKNOWN_THRESHOLD) * 100))
    lines = [f"# Gap Report — {d['flow_name']}", "",
             "Every gap found in the source. **LOOKUP** = about a well-known application: looked up in the official "
             "documentation before it can count as a blocker. **PLACEHOLDER_PROCESS** = logic unknown: built as a named "
             "placeholder subprocess with a note (raises an error until replaced), and the rest of the integration is built. "
             f"**BLOCKER** = not built: most of the integration's logic is unknown (above {pct}% of its steps), there is "
             "nothing to put a placeholder in, or the architect kept it blocking. **PLACEHOLDER** = connection, credential "
             "or environment value, tracked as `<PLACEHOLDER_*>`. **REVIEW** = built after the standard handling.", "",
             "## Build readiness", "",
             "| Component | Kind | Status | Unknown logic | Gaps | Blocked by dependency |", "|---|---|---|---|---|---|"]
    for c, v in sorted(d["components"].items(), key=lambda kv: (STATUS_ORDER[kv[1]["status"]] * -1, kv[0])):
        u = v.get("unknown_logic") or {}
        ul = f"{int(u.get('ratio', 0) * 100)}% ({u.get('unknown', 0)} of {u.get('steps', 0)} steps)" if u.get("unknown") else "-"
        lines.append(f"| {c} | {v['kind']} | **{v['status']}** | {ul} | {', '.join(v['gaps']) or '-'} | "
                     f"{', '.join(v['blocked_by_dependency']) or '-'} |")
    lines += ["", "## Gaps", "", "| Id | Severity | Category | Applies to | Finding | Resolution |", "|---|---|---|---|---|---|"]
    order = {"BLOCKER": 0, "LOOKUP": 1, "PLACEHOLDER_PROCESS": 2, "REVIEW": 3, "PLACEHOLDER": 4, "RESOLVED": 5, "INFO": 6}
    for g in sorted(d["gaps"], key=lambda g: (order.get(g["severity"], 9), g["id"])):
        res = g.get("resolution") or g.get("default_handling", "")
        if g["severity"] == "BLOCKER":
            res = "Not built: " + g.get("blocked_reason", "information needed")
        elif g["severity"] == "LOOKUP":
            res = f"Look up first ({', '.join(g['lookup']['apps'])})"
        lines.append(f"| {g['id']} | {g['severity']} | {g['category']} | {', '.join(g['components']) or '**project**'} | "
                     f"{g['finding'].replace('|', '/')} | {res.replace('|', '/') or '-'} |")
    if not d["gaps"]:
        lines.append("| - | - | - | - | No gaps found | - |")
    looked = [g for g in d["gaps"] if "lookup" in g]
    if looked:
        lines += ["", "## Documentation lookups (well-known applications)", "",
                  "| Gap | Application | Status | Details / what was searched | Sources |", "|---|---|---|---|---|"]
        for g in looked:
            lk = g["lookup"]
            detail = lk.get("info") or lk.get("searched") or "; ".join(lk.get("queries", [])[:2])
            src = ", ".join(lk.get("sources", []) or lk.get("references", []) or lk.get("pages", [])[:2])
            lines.append(f"| {g['id']} | {', '.join(lk['apps'])} | {lk['status']} | {detail.replace('|', '/')} | {src} |")
    if d.get("placeholder_processes"):
        lines += ["", "## Placeholder processes", "",
                  "| Process | Gap | How | Behaviour | Used by | Stands in for |", "|---|---|---|---|---|---|"]
        for p in d["placeholder_processes"]:
            lines.append(f"| {p['process']} | {p['gap']} | {'automatic' if p.get('auto') else 'architect'} | "
                         f"{'raises an error' if p['mode'] == 'fail' else 'passes documents through'} | "
                         f"{', '.join(p['components']) or 'project'} | {p['finding'].replace('|', '/')} |")
        lines += ["", "Replace each one with the real logic (`MODIFY PLAN: <gap> <the missing information>`, then "
                  "`/migrate`). `/deploy` refuses PROD while any placeholder process remains."]
    if any(gaps[g]["severity"] in ("BLOCKER", "REVIEW", "LOOKUP") for g in d["project_gaps"]):
        lines += ["", "Project-wide gaps (no single integration) put every integration in REVIEW until "
                  "`/migration-plan` applies the defaults (they then apply to all integrations)."]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("assess", "show", "lookups"):
        sub.add_parser(c).add_argument("--flow-name", required=True)
    r = sub.add_parser("resolve"); r.add_argument("--flow-name", required=True); r.add_argument("--gap", required=True); r.add_argument("--answer", required=True)
    a_ = sub.add_parser("accept"); a_.add_argument("--flow-name", required=True); a_.add_argument("--integration", required=True)
    sub.add_parser("apply-defaults").add_argument("--flow-name", required=True)
    at = sub.add_parser("attribute"); at.add_argument("--flow-name", required=True); at.add_argument("--gap", required=True)
    at.add_argument("--integration", action="append", required=True)
    ph = sub.add_parser("placeholder"); ph.add_argument("--flow-name", required=True); ph.add_argument("--gap", required=True, help="gap id or 'all'")
    ph.add_argument("--mode", choices=PLACEHOLDER_MODES, default="fail")
    cl = sub.add_parser("clear"); cl.add_argument("--flow-name", required=True); cl.add_argument("--gap", required=True)
    kb = sub.add_parser("keep-blocked"); kb.add_argument("--flow-name", required=True); kb.add_argument("--gap", required=True)
    th = sub.add_parser("threshold"); th.add_argument("--flow-name", required=True); th.add_argument("--percent", type=float, required=True)
    lk = sub.add_parser("lookup"); lk.add_argument("--flow-name", required=True); lk.add_argument("--gap", required=True)
    g_ = lk.add_mutually_exclusive_group(required=True)
    g_.add_argument("--found", metavar="DETAILS"); g_.add_argument("--not-found", action="store_true"); g_.add_argument("--reset", action="store_true")
    lk.add_argument("--source", action="append", default=[]); lk.add_argument("--searched", default="")
    a = ap.parse_args()
    try:
        if a.cmd == "lookups":
            pend = pending_lookups(a.flow_name)
            print(json.dumps(pend, indent=2))
            print(f"{len(pend)} gap(s) waiting for a documentation lookup.")
            return 0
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
        elif a.cmd == "keep-blocked":
            d = keep_blocked(a.flow_name, a.gap)
        elif a.cmd == "threshold":
            d = set_threshold(a.flow_name, a.percent)
        elif a.cmd == "lookup":
            if a.reset:
                d = reset_lookup(a.flow_name, a.gap)
            else:
                d = record_lookup(a.flow_name, a.gap, bool(a.found), a.found or "", a.source, a.searched)
        else:
            d = load(a.flow_name)
    except (KeyError, ValueError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    md = render_md(d)
    (_plan(a.flow_name) / "gap-report.md").write_text(md, encoding="utf-8")
    print(f"BUILDABLE: {', '.join(d['buildable']) or '-'}")
    print(f"REVIEW:    {', '.join(d['review']) or '-'}")
    if d.get("lookup"):
        print(f"LOOKUP:    {', '.join(d['lookup'])}  (documentation lookups pending: {', '.join(d.get('pending_lookups', []))})")
    print(f"BLOCKED:   {', '.join(d['blocked']) or '-'}")
    if d.get("placeholder_processes"):
        print(f"PLACEHOLDER PROCESSES: {', '.join(p['process'] + (' (auto)' if p.get('auto') else '') for p in d['placeholder_processes'])}")
    print(f"Gap report: {_plan(a.flow_name) / 'gap-report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
