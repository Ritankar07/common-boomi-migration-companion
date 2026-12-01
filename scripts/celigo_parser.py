"""
celigo_parser.py — parses a Celigo integrator.io integration export into a
common_ir.IntegrationIR, per
`references/migration-mapping/celigo-webmethods-iib-mapping.md` sections 2.1-2.4.

A Celigo integration (see `celigo-source/README.md`) is a directory containing JSON
resources exported from the platform or pulled via the Celigo API:
  integration.json          — container: name, ID, flows, settings
  flows/*.json              — Flow Builder: pageGenerators (sources), pageProcessors
                              (imports / lookups), routers + branches, schedule, _runNextFlowIds
                              (legacy flows: _exportId / _importId(s) are also read)
  exports/*.json            — adaptorType, connection, endpoint / query / object, type
                              (delta / once / webhook), filter, transform, paging, hooks
  imports/*.json            — adaptorType, connection, operation / object / endpoint, mapping
                              (fields, lists, mapping v2), lookups, filter, hooks
  connections/*.json        — type, name, auth type (values never read)
  scripts/*.js | *.json     — JavaScript hooks (content in .js, or "content" in .json)
  shared/** is searched too.

Integration structure: every enabled flow is one integration -> MAIN_<Flow>. A flow that is
only started by another flow's _runNextFlowIds is folded into its caller (single caller) or
becomes a Common_ subprocess (2+ callers), using the same call-graph logic as webMethods.

Best-effort against Celigo's documented JSON shapes; anything unrecognised is reported, not
guessed. Validate against a real export from the actual account before production use.

Usage:
    python scripts/celigo_parser.py path/to/IntegrationFolder [--json] [--outline]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from pathlib import Path

import common_ir as ir_mod

HOOK_COMPLEXITY_SIGNALS = {
    r"\bfor\s*\(|\bwhile\s*\(|\.forEach\(|\.map\(": "loops",
    r"\bfetch\(|\brequire\(|\bhttp\b|\bimport\s": "external calls / modules",
    r"\btry\s*\{": "error handling",
    r"\.then\(|async\s+function|\bawait\b": "async logic",
    r"\bnew\s+RegExp|/[^/\n]+/[gimsuy]*\.test\(": "regular expressions",
}
ADAPTOR_TARGET = {
    "HTTP": "HTTP Client connector operation (preferred over REST Client)",
    "REST": "HTTP Client connector operation (preferred over REST Client)",
    "Salesforce": "Salesforce connector operation",
    "NetSuite": "NetSuite connector operation",
    "FTP": "FTP / SFTP connector operation",
    "S3": "Amazon S3 / Disk V2 connector operation",
    "RDBMS": "Database (V2) connector operation",
    "Webhook": "LISTENER_ (WSS listener) → MAIN_ (Passthrough)",
    "As2": "AS2 / Trading Partner",
    "Mongodb": "MongoDB connector",
    "DynamoDB": "DynamoDB connector",
    "Wrapper": "Custom connector (wrapper) — review",
    "Simple": "Data passthrough / file definition",
}


def _load_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (json.JSONDecodeError, OSError):
        return None


def _all(root: Path, sub: str, pattern: str = "*.json") -> list[Path]:
    return sorted({p for p in root.rglob(pattern) if p.parent.name == sub})


def _adaptor(res: dict) -> str:
    a = res.get("adaptorType") or ""
    return re.sub(r"(Export|Import|DistributedImport|DistributedExport)$", "", a) or "unknown"


def _target(adaptor: str) -> str:
    return next((v for k, v in ADAPTOR_TARGET.items() if adaptor.lower().startswith(k.lower())), f"{adaptor} connector operation")


def _endpoint_summary(res: dict) -> str:
    """Operation detail without values that are secrets (queries/URIs are kept; they are code)."""
    for key in ("http", "rest"):
        h = res.get(key) or {}
        if h:
            m, u = h.get("method"), h.get("relativeURI")
            m = ",".join(m) if isinstance(m, list) else m
            u = ",".join(u) if isinstance(u, list) else u
            return f"{m or ''} {u or ''}".strip()
    sf = res.get("salesforce") or {}
    if sf:
        return f"{sf.get('operation', '')} {sf.get('sObjectType', '')} {((sf.get('soql') or {}).get('query') or '')[:120]}".strip()
    ns = res.get("netsuite") or res.get("netsuite_da") or {}
    if ns:
        return f"{ns.get('operation', '')} {ns.get('recordType', '')} {str(ns.get('searches') or ns.get('restlet') or '')[:80]}".strip()
    for key in ("ftp", "s3"):
        f = res.get(key) or {}
        if f:
            return f"{f.get('directoryPath', '')}/{f.get('fileName') or f.get('fileNameStartsWith') or '*'}"
    rd = res.get("rdbms") or {}
    if rd:
        q = rd.get("query")
        q = q[0] if isinstance(q, list) and q else q
        return (q or "")[:120]
    return ""


def _filter_summary(f) -> str:
    if not f:
        return ""
    if isinstance(f, dict):
        if f.get("type") == "script":
            return "script filter"
        rules = (f.get("expression") or {}).get("rules") or f.get("rules")
        return json.dumps(rules)[:160] if rules else json.dumps(f)[:160]
    return str(f)[:160]


def _hooks(res: dict) -> list[dict]:
    out = []
    for stage, h in (res.get("hooks") or {}).items():
        if isinstance(h, dict) and (h.get("_scriptId") or h.get("function")):
            out.append({"stage": stage, "script": str(h.get("_scriptId", "")), "function": h.get("function", "")})
    return out


def _mapping_rows(imp: dict) -> list[dict]:
    rows = []
    m = imp.get("mapping") or {}
    if isinstance(m, dict):
        for f in m.get("fields", []) or []:
            rows.append({**f, "_path": ""})
        for lst in m.get("lists", []) or []:
            for f in lst.get("fields", []) or []:
                rows.append({**f, "_path": f"{lst.get('generate', '')}[]/"})

    def v2(items, prefix=""):
        for f in items or []:
            gen = f"{prefix}{f.get('generate', '')}"
            if f.get("mappings"):
                v2(f["mappings"], gen + ("[]/" if f.get("dataType", "").endswith("array") else "/"))
            else:
                rows.append({**f, "generate": gen, "_path": ""})
    v2(imp.get("mappings") or (m.get("mappings") if isinstance(m, dict) else None))
    return rows


def parse_integration(integration_dir: Path, entry_points: list[str] | None = None) -> ir_mod.IntegrationIR:
    from webmethods_parser import build_consolidation
    if not integration_dir.exists():
        raise FileNotFoundError(f"Integration directory not found: {integration_dir}")

    integ = next((_load_json(p) for p in sorted(integration_dir.rglob("integration.json"))), None)
    name = (integ or {}).get("name", integration_dir.name)
    ir = ir_mod.IntegrationIR(source_platform="celigo", source_id=integration_dir.name, business_name=name)
    if not integ:
        ir.unresolved_questions.append("integration.json not found — integration-level settings unavailable; flows are still parsed.")

    def index(sub):
        out = {}
        for p in _all(integration_dir, sub):
            d = _load_json(p)
            if d:
                out[str(d.get("_id", p.stem))] = {**d, "_file": str(p.relative_to(integration_dir))}
            else:
                ir.unresolved_questions.append(f"{p.relative_to(integration_dir)}: could not be parsed as JSON — BLOCKER for anything that uses it.")
        return out

    flows, exports, imports, conns = index("flows"), index("exports"), index("imports"), index("connections")
    scripts = {}
    for p in _all(integration_dir, "scripts", "*.js"):
        scripts[p.stem] = {"name": p.stem, "content": p.read_text(encoding="utf-8", errors="replace"), "_file": str(p.relative_to(integration_dir))}
    for p in _all(integration_dir, "scripts"):
        d = _load_json(p)
        if d:
            scripts[str(d.get("_id", p.stem))] = {"name": d.get("name", p.stem), "content": d.get("content", ""), "_file": str(p.relative_to(integration_dir))}
    if not flows:
        ir.unresolved_questions.append("No flow JSON files found — nothing to migrate for this integration.")
        ir_mod.score_dimension(ir, "artifacts", "red", "no flows")
        ir.complexity.rollup()
        return ir

    fname = {fid: f.get("name") or fid for fid, f in flows.items()}
    enabled = {fid for fid, f in flows.items() if not f.get("disabled")}
    for fid in sorted(set(flows) - enabled):
        ir.unresolved_questions.append(f"[{fname[fid]}] Flow is disabled in Celigo — not migrated unless the architect includes it (coverage: dropped with reason).")
    # call graph over flows: _runNextFlowIds
    steps_for_graph = {fname[f]: [{"type": "INVOKE", "name": fname.get(n, n), "attrs": {"SERVICE": fname.get(n, n)}}
                                  for n in flows[f].get("_runNextFlowIds", []) or [] if n in enabled]
                       for f in enabled}
    cons = build_consolidation(steps_for_graph, [], entry_points)
    ir.consolidation = cons
    s2c = cons.get("service_to_component", {})

    worst = {d: "green" for d in ("orchestration", "transformation", "connectivity", "transactions", "artifacts")}
    why = {d: set() for d in worst}

    def bump(dim, tier, reason):
        if ir_mod.TIER_RANK[tier] > ir_mod.TIER_RANK[worst[dim]]:
            worst[dim] = tier; why[dim] = set()
        if tier == worst[dim] and tier != "green":
            why[dim].add(reason)

    usage: dict[str, set] = {}
    outlines: dict[str, list[str]] = {}
    triggers: dict[str, dict] = {}
    seen_conn = set()

    for fid in sorted(enabled):
        flow = flows[fid]
        fl = fname[fid]
        comp = s2c.get(fl, "")
        tag = f"[{fl}]"
        lines: list[str] = []
        k = 0

        def add(stype, cfg, text, depth=0):
            nonlocal k
            sid = f"{fl}#{k}:{stype.upper()}"
            k += 1
            ir.steps.append(ir_mod.Step(id=sid, type=stype, config={"source_service": fl, "boomi_component": comp, **cfg},
                                        source_locator=flow["_file"]))
            ir_mod.merge_traceability(ir, source_ref=flow["_file"], ir_ref=sid)
            lines.append("  " * depth + "- " + text)

        def resource(kind: str, rid: str, role: str, depth: int, extra: dict | None = None):
            src = (exports if kind == "export" else imports).get(str(rid))
            if src is None:
                ir.unresolved_questions.append(f"{tag} {kind} '{rid}' referenced by the flow is not in the export. "
                                               f"BLOCKER: re-export the integration with its {kind}s.")
                add("invoke", {"celigo": f"{kind}:{rid}", "boomi_target": "unknown"}, f"{role} {kind} {rid} (MISSING)", depth)
                return None
            usage.setdefault(f"{kind}:{rid}", set()).add(fl)
            ad = _adaptor(src)
            ep = _endpoint_summary(src)
            cfg = {"celigo": f"{kind}:{rid}", "name": src.get("name", ""), "adaptor": ad, "endpoint": ep,
                   "boomi_target": _target(ad), "filter": _filter_summary(src.get("filter")), "hooks": _hooks(src),
                   "type": src.get("type", ""), **(extra or {})}
            if src.get("delta"):
                cfg["delta"] = (src.get("delta") or {}).get("dateField", "delta")
                bump("connectivity", "amber", "delta exports")
            if (src.get("http") or {}).get("paging"):
                cfg["paging"] = (src["http"]["paging"] or {}).get("method", "paging")
            if src.get("transform"):
                cfg["transform"] = "transform rules"
                for rule_set in ((src.get("transform") or {}).get("rules") or []):
                    for r in rule_set if isinstance(rule_set, list) else [rule_set]:
                        if isinstance(r, dict) and r.get("extract"):
                            ir.mappings.append(ir_mod.Mapping(source=f"{fl}:{r['extract']}", target=r.get("generate", ""), functions=["export transform"]))
            cid = str(src.get("_connectionId") or "")
            if cid:
                c = conns.get(cid)
                cname = (c or {}).get("name") or cid
                cfg["connection"] = cname
                if cid not in seen_conn:
                    seen_conn.add(cid)
                    ir.connections.append(ir_mod.ConnectorOperation(logical_name=cname, connector=(c or {}).get("type", ad),
                                                                    secret_ref="<PLACEHOLDER_CREDENTIAL>"))
                    ir.unresolved_questions.append(f"Connection '{cname}' ({(c or {}).get('type', ad)}) — endpoint and credentials are not migrated; "
                                                   f"the Boomi connection uses <PLACEHOLDER_*> values.")
            elif ad not in ("Webhook", "Simple"):
                ir.unresolved_questions.append(f"{tag} {kind} '{src.get('name', rid)}' has no connection — BLOCKER: the source/target system names no system.")
            for h in cfg["hooks"]:
                sc = scripts.get(h["script"])
                if sc is None:
                    ir.unresolved_questions.append(f"{tag} {h['stage']} hook script '{h['script']}' ({h['function']}) is not in the export. "
                                                   f"BLOCKER: the hook's logic is unknown until the script is exported.")
                else:
                    sig = [lbl for rx, lbl in HOOK_COMPLEXITY_SIGNALS.items() if re.search(rx, sc["content"])]
                    h["signals"] = sig
                    ir.unresolved_questions.append(f"{tag} JavaScript {h['stage']} hook '{sc['name']}.{h['function']}' — script code to translate "
                                                   f"(map function / Decision / Groovy){' — ' + ', '.join(sig) if sig else ''}; review.")
                    bump("transformation", "amber" if sig else "green", "JS hooks")
            if kind == "import":
                for f in _mapping_rows(src):
                    gen = f"{f.get('_path', '')}{f.get('generate', '')}"
                    if f.get("hardCodedValue") is not None:
                        ir.mappings.append(ir_mod.Mapping(source=f"{fl}:(constant)", target=gen, default=str(f["hardCodedValue"])))
                    else:
                        ir.mappings.append(ir_mod.Mapping(source=f"{fl}:{f.get('extract', '?')}", target=gen,
                                                          lookup=f.get("lookupName"), condition=(f.get("conditional") or {}).get("when") if isinstance(f.get("conditional"), dict) else f.get("conditional"),
                                                          functions=[f["dataType"]] if f.get("dataType") else []))
                for lk in src.get("lookups", []) or []:
                    ir.mappings.append(ir_mod.Mapping(source=f"{fl}:lookup:{lk.get('name')}", target="(cross reference)",
                                                      lookup=lk.get("name"), functions=["static map" if lk.get("map") else "dynamic lookup"]))
                if not _mapping_rows(src) and ad not in ("Simple",):
                    ir.unresolved_questions.append(f"{tag} import '{src.get('name', rid)}' has no field mapping in the export (mapping may be done in a hook "
                                                   f"or passthrough) — review.")
            text = f"{role} {kind.upper()} \"{src.get('name', rid)}\" [{ad}] {ep}".rstrip() + (f"  filter: {cfg['filter']}" if cfg["filter"] else "") \
                + "".join(f"  hook {h['stage']}" for h in cfg["hooks"])
            add("extract" if role == "SOURCE" else "lookup" if kind == "export" else "load", cfg, text, depth)
            return src

        # trigger
        pg = flow.get("pageGenerators") or ([{"_exportId": flow["_exportId"]}] if flow.get("_exportId") else [])
        sched = flow.get("schedule") or next((p.get("schedule") for p in pg if p.get("schedule")), None)
        webhook = any(_adaptor(exports.get(str(p.get("_exportId")), {})) == "Webhook" or exports.get(str(p.get("_exportId")), {}).get("type") == "webhook" for p in pg)
        trig = "listener" if webhook else "schedule" if sched else ""
        triggers[fl] = {"trigger": trig, "schedule": sched or "", "timezone": flow.get("timezone", "")}
        for i_ in cons.get("integrations", []):
            if i_["entry_service"] == fl:
                i_["trigger"], i_["is_listener"], i_["schedule"] = trig or "unknown", webhook, sched or ""
                if not trig:
                    ir.unresolved_questions.append(f"{tag} Trigger not specified — the flow has no schedule, no webhook source and no preceding flow "
                                                   f"(run on demand?). BLOCKER: state how it is started in Boomi (schedule / API / manual).")
        add("trigger", {"trigger": trig, "schedule": sched or "", "boomi_target": "LISTENER_ (WSS)" if webhook else "Process schedule" if sched else "?"},
            f"TRIGGER {trig or 'unknown'} {sched or ''}".rstrip())
        for p in pg:
            resource("export", p.get("_exportId"), "SOURCE", 0)
        for p in pg:
            if not p.get("_exportId"):
                ir.unresolved_questions.append(f"{tag} page generator without an export (application/integration app step) — BLOCKER: describe the source.")

        def processors(pps, depth):
            for pp in pps or []:
                t = pp.get("type") or ("import" if pp.get("_importId") else "export")
                rid = pp.get("_importId") if t == "import" else pp.get("_exportId")
                extra = {"proceed_on_failure": bool(pp.get("proceedOnFailure"))}
                rm = pp.get("responseMapping") or {}
                for f in (rm.get("fields") or []) + [x for l in rm.get("lists") or [] for x in l.get("fields") or []]:
                    ir.mappings.append(ir_mod.Mapping(source=f"{fl}:response:{f.get('extract', '')}", target=f.get("generate", ""), functions=["response mapping"]))
                if pp.get("proceedOnFailure"):
                    bump("transactions", "amber", "proceed-on-failure steps")
                resource(t, rid, "LOOKUP" if t == "export" else "DESTINATION", depth, extra)
                for stage, h in (pp.get("hooks") or {}).items():
                    if isinstance(h, dict) and h.get("_scriptId") and h["_scriptId"] not in scripts:
                        ir.unresolved_questions.append(f"{tag} {stage} hook script '{h['_scriptId']}' is not in the export. BLOCKER: export the script.")

        processors(flow.get("pageProcessors") or ([{"type": "import", "_importId": x} for x in (flow.get("_importIds") or ([flow["_importId"]] if flow.get("_importId") else []))]), 0)
        for r in flow.get("routers") or []:
            mode = r.get("routeRecordsTo", "first_matching_branch")
            using = r.get("routeRecordsUsing", "input_filters")
            add("decision", {"boomi_target": "Route / Decision" if mode == "first_matching_branch" else "Branch + Decisions (all matching)",
                             "route_mode": mode, "using": using, "branches": [b.get("name") for b in r.get("branches") or []]},
                f"ROUTER {mode} using {using}")
            bump("orchestration", "amber", "routers")
            if using == "script":
                sid_ = str((r.get("script") or {}).get("_scriptId", ""))
                if sid_ not in scripts:
                    ir.unresolved_questions.append(f"{tag} router script '{sid_}' is not in the export. BLOCKER: export the script.")
            for b in r.get("branches") or []:
                lines.append("  " + f"- BRANCH \"{b.get('name', '')}\" when {_filter_summary(b.get('inputFilter')) or 'always'}")
                processors(b.get("pageProcessors"), 2)
        if flow.get("_runNextFlowIds"):
            nxt = [fname.get(n, n) for n in flow["_runNextFlowIds"]]
            lines.append(f"- THEN RUN {', '.join(nxt)}")
            for n in flow["_runNextFlowIds"]:
                if n not in flows:
                    ir.unresolved_questions.append(f"{tag} next flow '{n}' is not in the export. BLOCKER: export it, or confirm it is out of scope.")
        outlines[fl] = lines

    shared_ops = {k: sorted(v) for k, v in usage.items() if len(v) > 1}
    cons["flow_outlines"] = outlines
    cons["shared_operations"] = shared_ops
    cons["triggers"] = triggers
    for dim, tier in worst.items():
        ir_mod.score_dimension(ir, dim, tier, ", ".join(sorted(why[dim])) or f"{len(enabled)} flow(s) parsed")
    for svc in cons.get("unreachable_cycles", []):
        ir.unresolved_questions.append(f"Flow '{svc}' is not reachable from any integration entry point (only chained in a cycle). "
                                       f"BLOCKER: confirm which flow starts the chain (re-run with --entry).")
    if len(cons.get("integrations", [])) == 1:
        t = cons["integrations"][0].get("trigger")
        ir.trigger = ir_mod.Trigger(type={"listener": "webhook", "schedule": "schedule"}.get(t, "manual"), configuration={})
    ir.complexity.rollup()
    return ir


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("integration_dir", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--outline", action="store_true")
    parser.add_argument("--entry", action="append", help="override the flow(s) that start an integration (flow name)")
    args = parser.parse_args()
    try:
        ir = parse_integration(args.integration_dir, args.entry)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(ir.to_dict(), indent=2))
        return 0
    c = ir.consolidation or {}
    print(f"Integration: {ir.source_id} ({ir.business_name})  [{ir.complexity.tier.upper()}]")
    print(f"  Steps: {len(ir.steps)}  Mappings: {len(ir.mappings)}  Connections: {len(ir.connections)}  Contracts: {len(ir.contracts)}")
    for dim, v in ir.complexity.dimensions.items():
        print(f"  {dim}: {v['tier']} — {v['reason']}")
    for i in c.get("integrations", []):
        print(f"    PROCESS {i['process']} [{i.get('trigger', '')}] <- {i['source_flow_count']} flow(s); calls: {', '.join(i['calls_shared']) or '-'}")
    for sp in c.get("shared_subprocesses", []):
        print(f"    SUBPROCESS {sp['process']} used by {', '.join(sp['used_by'])}")
    for op, users in c.get("shared_operations", {}).items():
        print(f"    SHARED OPERATION {op} used by {', '.join(users)}")
    if args.outline:
        for fl, lines in c.get("flow_outlines", {}).items():
            print(f"\n  {fl}:")
            for ln in lines:
                print(f"    {ln}")
    for q in ir.unresolved_questions:
        print(f"  ! {q}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
