"""
tibco_parser.py — parses a TIBCO BusinessWorks project (BW 5.x and BW 6.x / CE) into a
common_ir.IntegrationIR, the same shape the IIB, webMethods and Celigo parsers produce.

Supported source layouts (see `tibco-source/README.md`):
  BW 5.x   Processes/**/*.process   (pd:ProcessDefinition XML: starter / activity / group /
                                     transition), *.substvar global variables, shared
                                     resources (*.sharedjdbc, *.sharedjmscon, *.httpConnection,
                                     ...), *.xsd / *.wsdl / *.dtd schemas
  BW 6.x   **/*.bwp                 (BPEL-style process: receive / invoke / if / forEach /
                                     scope-catch, plus tibex:activityExtension activities),
                                     *.substvar, *.xsd / *.wsdl, module descriptors

Like webmethods_parser, this is a best-effort structural parser. Real BW exports vary by
version and plugin set: anything it cannot classify is flagged (unresolved_questions /
artifacts dimension) rather than guessed. Validate against a real export from the actual
tenant before relying on it for production migrations.

Integration structure: every process that has a starter (event source / timer / receive) or
that nothing else calls is an integration entry point. Processes called via Call Process
are analysed with the same call-graph logic as webMethods (webmethods_parser.build_consolidation):
single-use callees fold into one MAIN_ process; processes shared by 2+ integrations become
Common_ subprocesses.

Usage:
    python scripts/tibco_parser.py path/to/Project [--json] [--entry Processes.Orders.Create]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from pathlib import Path

from lxml import etree

import common_ir as ir_mod
from webmethods_parser import build_consolidation

# category -> (IR step type, Boomi target pattern, dimension, tier)
TIBCO_MAP = {
    "starter_listener": ("trigger", "Start shape (listener) — thin listener + Passthrough-Start subprocess", "connectivity", "green"),
    "starter_schedule": ("trigger", "Start shape with process schedule", "orchestration", "green"),
    "starter_file": ("trigger", "Start shape with Disk/FTP/SFTP listen or schedule", "connectivity", "green"),
    "mapper": ("map", "Boomi Map / Set Properties", "transformation", "green"),
    "parse_render": ("map", "Boomi Profile + Map (XML/JSON/flat-file parse or render)", "transformation", "green"),
    "call_process": ("invoke", "Process Call (common subprocess) or folded into MAIN process", "orchestration", "green"),
    "db": ("invoke", "Database connector operation", "connectivity", "green"),
    "messaging": ("invoke", "JMS / messaging connector operation", "connectivity", "green"),
    "http_soap": ("invoke", "HTTP Client (preferred) / SOAP connector operation", "connectivity", "green"),
    "file": ("invoke", "Disk / FTP / SFTP connector operation", "connectivity", "green"),
    "mail": ("invoke", "Mail connector operation", "connectivity", "green"),
    "reply": ("load", "Return Documents / Response (listener reply)", "orchestration", "green"),
    "log": ("invoke", "Notify / Message shape (logging)", "orchestration", "green"),
    "choice": ("decision", "Decision or Route", "orchestration", "amber"),
    "loop": ("loop", "Document flow, Map looping or process loop", "orchestration", "amber"),
    "parallel": ("sequence", "Branch / parallel paths with Flow Control", "orchestration", "amber"),
    "error": ("error", "Try/Catch and exception handling", "transactions", "amber"),
    "txn": ("sequence", "Controlled process paths / retry / idempotency design", "transactions", "amber"),
    "checkpoint": ("sequence", "No direct equivalent — redesign recovery (RED)", "transactions", "red"),
    "java": ("invoke", "Data Process / Groovy script or Map function — port the algorithm", "transformation", "amber"),
    "sleep": ("invoke", "Flow Control / process schedule design", "orchestration", "amber"),
    "unknown": ("invoke", "Unrecognised activity — BLOCKER until its behaviour is known", "artifacts", "amber"),
}

# Ordered (regex on lower-cased activity type, category). First match wins.
CLASSIFIERS = [
    (r"checkpoint", "checkpoint"),
    (r"callprocess|call.?process|subprocess|callsubprocess", "call_process"),
    (r"catch|rethrow|generateerror|generate.?error|throw|fault|\.error", "error"),
    (r"critical|waitnotify|wait.?for|notify|lock|rollback|commit|transaction|sync", "txn"),
    (r"parsexml|renderxml|xmlparse|xmlrender|parsejson|renderjson|parsedata|renderdata|parse|render", "parse_render"),
    (r"mapper|assign|xslt|transform|mapping", "mapper"),
    (r"java", "java"),
    (r"jdbc|sql|database|\.db", "db"),
    (r"jms|ems|rvsend|rvreceive|\.rv\.|kafka|mq|tibrv|ftl", "messaging"),
    (r"http|soap|rest|wsdl|invoke|webservice|\.ws", "http_soap"),
    (r"file|ftp|sftp|disk", "file"),
    (r"mail|smtp|pop3|imap", "mail"),
    (r"log", "log"),
    (r"sleep", "sleep"),
    (r"reply|response", "reply"),
]
STARTER_HINTS = re.compile(r"receiver|receive|listener|eventsource|subscriber|poller|timer|onstartup|scheduler|starter|onmessage")
LISTENER_HINTS = re.compile(r"http|soap|rest|jms|ems|rv|tcp|mail|ws|kafka|mq")
SCHEDULE_HINTS = re.compile(r"timer|schedul|onstartup|cron")
FILE_HINTS = re.compile(r"file|ftp|sftp|disk")
LOOP_GROUP = re.compile(r"loop|repeat|while|iterate|foreach|forEach", re.I)
TXN_GROUP = re.compile(r"critical|transaction|lock|checkpoint", re.I)
RESOURCE_RE = re.compile(r"\.(shared\w+|\w*[Cc]onnection|\w*[Rr]esource|jdbc\w*|substvar)$")
BPEL_MAP = {
    "receive": "starter_listener", "pick": "starter_listener", "reply": "reply",
    "invoke": "http_soap", "assign": "mapper", "if": "choice", "while": "loop",
    "repeatuntil": "loop", "foreach": "loop", "flow": "parallel", "catch": "error",
    "catchall": "error", "throw": "error", "rethrow": "error", "compensate": "txn",
    "compensatescope": "txn", "wait": "sleep",
}


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _child_text(el, name: str) -> str:
    for c in el:
        if _local(c).lower() == name.lower() and (c.text or "").strip():
            return c.text.strip()
    return ""


def _dotted(ref: str) -> str:
    ref = ref.strip().replace("\\", "/").lstrip("/")
    ref = re.sub(r"\.(process|bwp|bwsp)$", "", ref, flags=re.I)
    return ref.replace("/", ".").replace(":", ".")


def _resolve_ref(ref: str, names: set[str]) -> str:
    """Call refs are project-relative ('/Processes/Orders/Create.process') while canonical
    names are package-relative; match exact, then by dotted suffix."""
    d = _dotted(ref)
    if d in names:
        return d
    hits = sorted(n for n in names if n.endswith("." + d) or d.endswith("." + n))
    return hits[0] if len(hits) == 1 else d


def _classify(type_str: str) -> str:
    t = (type_str or "").lower()
    for rx, cat in CLASSIFIERS:
        if re.search(rx, t):
            return cat
    return "unknown"


def _config_info(el) -> dict:
    info = {"process_ref": "", "resources": []}
    for d in el.iter():
        ln = _local(d).lower()
        txt = (d.text or "").strip()
        if ln in ("processname", "subprocessname", "subprocess") and txt and not info["process_ref"]:
            info["process_ref"] = txt
        for v in (txt, *[str(x) for x in d.attrib.values()]):
            if v and RESOURCE_RE.search(v) and v not in info["resources"]:
                info["resources"].append(v)
    return info


XSL = "http://www.w3.org/1999/XSL/Transform"
SUMMARY_KEYS = re.compile(r"(?i)^(statement|sqlStatement|sql|destination|destinationQueue|destinationTopic|queue|topic|subject|"
                          r"url|uri|host|path|resourcePath|method|httpMethod|fileName|filename|directory|operation|"
                          r"soapAction|serviceName|portName|tableName|procedureName|timeout|maxRows|commit)$")


def _walk_bindings(el, path: list[str], loop: str, cond: str, out: list[dict]):
    for c in el:
        if not isinstance(c.tag, str):
            continue
        q = etree.QName(c)
        if q.namespace == XSL:
            ln = q.localname
            if ln in ("value-of", "copy-of"):
                out.append({"target": "/".join(path), "source": c.get("select", ""), "kind": ln, "loop": loop, "condition": cond})
            elif ln == "for-each":
                _walk_bindings(c, path, c.get("select", ""), cond, out)
            elif ln in ("if", "when"):
                _walk_bindings(c, path, loop, c.get("test", ""), out)
            elif ln == "attribute":
                _walk_bindings(c, path + ["@" + (c.get("name") or "")], loop, cond, out)
            else:
                _walk_bindings(c, path, loop, cond, out)
        else:
            _walk_bindings(c, path + [q.localname], loop, cond, out)


def _bindings(el) -> list[dict]:
    """Mapper / activity input bindings -> [{target, source(XPath), kind, loop, condition}]"""
    out: list[dict] = []
    for b in el.iter():
        if not isinstance(b.tag, str):
            continue
        ln = _local(b).lower()
        if ln == "inputbindings":
            _walk_bindings(b, [], "", "", out)
        elif ln == "inputbinding" and b.get("expression"):
            try:  # BW6 stores the XSLT as an escaped string
                _walk_bindings(etree.fromstring(b.get("expression").encode("utf-8")), [], "", "", out)
            except etree.XMLSyntaxError:
                out.append({"target": "(unparsed binding)", "source": b.get("expression")[:120], "kind": "raw", "loop": "", "condition": ""})
    # drop the stylesheet/template wrapper names from target paths
    for o in out:
        o["target"] = "/".join(x for x in o["target"].split("/") if x not in ("stylesheet", "template", ""))
    return out


def _summary(el) -> dict:
    out = {}
    cfg = next((c for c in el if isinstance(c.tag, str) and _local(c).lower() == "config"), None)
    for d in (cfg.iter() if cfg is not None else []):
        if isinstance(d.tag, str) and SUMMARY_KEYS.match(_local(d)) and (d.text or "").strip():
            out[_local(d)] = " ".join(d.text.split())[:200]
    return out


def outline_bw5(acts: list[dict]) -> list[str]:
    by = {a["name"]: a for a in acts if not a["type"].endswith("-transition")}
    start = next((a["name"] for a in acts if a["starter"]), "Start")
    lines, seen = [], set()

    def walk(nm, depth, via):
        a = by.get(nm)
        label = f"[{via}] " if via else ""
        if nm in ("End", "end"):
            lines.append("  " * depth + f"- {label}END"); return
        if a is None:
            if nm != "Start":
                lines.append("  " * depth + f"- {label}{nm}")
            for t in TRANS.get(nm, []):
                walk(t["to"], depth if nm == "Start" else depth + 1, t["cond_text"])
            return
        if nm in seen:
            lines.append("  " * depth + f"- {label}↺ {nm}"); return
        seen.add(nm)
        extra = "; ".join(f"{k}={v}" for k, v in a.get("summary", {}).items())
        nb = len(a.get("bindings", []))
        lines.append("  " * depth + f"- {label}{a['cat'].upper()} \"{nm}\" ({a['type'].split('.')[-1]})"
                     + (f" {extra}" if extra else "") + (f"  [{nb} field bindings]" if nb else ""))
        for t in TRANS.get(nm, []) or (TRANS.get("Start", []) if a["starter"] else []):
            walk(t["to"], depth + 1, t["cond_text"])

    walk(start, 0, "")
    return lines


TRANS: dict = {}


def _parse_bw5(root) -> list[dict]:
    acts, transitions = [], []
    for el in root.iter():
        ln = _local(el).lower()
        if ln in ("starter", "activity", "group"):
            typ, name = _child_text(el, "type"), (el.get("name") or _child_text(el, "name"))
            if ln == "group":
                cat = "error" if "catch" in typ.lower() else "loop" if LOOP_GROUP.search(typ) else "txn"
                if "checkpoint" in typ.lower():
                    cat = "checkpoint"
            elif ln == "starter":
                tl = typ.lower()
                cat = ("starter_schedule" if SCHEDULE_HINTS.search(tl) else
                       "starter_file" if FILE_HINTS.search(tl) and not LISTENER_HINTS.search(tl) else "starter_listener")
            else:
                cat = _classify(typ)
            acts.append({"name": name or typ or ln, "type": typ, "cat": cat, "starter": ln == "starter",
                         "cfg": _config_info(el), "bindings": _bindings(el) if ln != "group" else [], "summary": _summary(el)})
        elif ln == "transition":
            ct = _child_text(el, "conditionType").lower()
            transitions.append({"from": _child_text(el, "from"), "to": _child_text(el, "to"), "cond": ct,
                                "cond_text": (_child_text(el, "xpath") if ct == "xpath" else ct if ct not in ("", "always") else "")})
    by_from: dict[str, list[dict]] = {}
    for t in transitions:
        by_from.setdefault(t["from"], []).append(t)
    TRANS.clear(); TRANS.update(by_from)
    if acts:
        acts[0]["outline"] = outline_bw5(acts)
    for frm, ts in by_from.items():
        if any(t["cond"] == "error" for t in ts):
            acts.append({"name": f"{frm} (error transition)", "type": "error-transition", "cat": "error", "starter": False, "cfg": {"process_ref": "", "resources": []}})
        cond = [t for t in ts if t["cond"] not in ("", "always", "error")]
        if cond:
            acts.append({"name": f"{frm} (conditional transitions)", "type": "xpath-transition", "cat": "choice", "starter": False, "cfg": {"process_ref": "", "resources": []}})
    return acts


def _parse_bw6(root) -> list[dict]:
    acts = []
    for el in root.iter():
        ln = _local(el).lower()
        if ln == "activityextension":
            typ = next((v for k, v in el.attrib.items() if etree.QName(k).localname.lower() == "activitytypeid"), "") or el.get("name", "")
            name = el.get("name") or typ
            cat = "starter_schedule" if SCHEDULE_HINTS.search(typ.lower()) else None
            if cat is None:
                tl = typ.lower()
                if STARTER_HINTS.search(tl) and not re.search(r"callprocess|send|invoke", tl):
                    cat = "starter_file" if FILE_HINTS.search(tl) and not LISTENER_HINTS.search(tl) else "starter_listener"
                else:
                    cat = _classify(typ)
            acts.append({"name": name, "type": typ, "cat": cat, "starter": cat.startswith("starter"), "cfg": _config_info(el),
                         "bindings": _bindings(el), "summary": _summary(el)})
        elif ln in BPEL_MAP:
            if ln == "receive" and el.get("createInstance", "").lower() != "yes":
                continue
            cat = BPEL_MAP[ln]
            if cat == "starter_listener":
                pass
            acts.append({"name": el.get("name") or ln, "type": f"bpel:{ln}", "cat": cat, "starter": cat.startswith("starter"),
                         "cfg": _config_info(el), "bindings": _bindings(el), "summary": _summary(el),
                         "depth": sum(1 for _ in el.iterancestors()) - 1})
    if acts:
        base = min(a.get("depth", 0) for a in acts)
        acts[0]["outline"] = ["  " * max(0, a.get("depth", base) - base) + f"- {a['cat'].upper()} \"{a['name']}\" ({a['type'].split('.')[-1]})"
                              + (f"  [{len(a['bindings'])} field bindings]" if a.get("bindings") else "") for a in acts]
    return acts


def _service_name(path: Path, package_dir: Path) -> str:
    rel = path.relative_to(package_dir).with_suffix("")
    return ".".join(rel.parts)


def _process_files(package_dir: Path) -> list[Path]:
    return sorted(list(package_dir.rglob("*.process")) + list(package_dir.rglob("*.bwp")))


def parse_package(package_dir: Path, entry_points: list[str] | None = None) -> ir_mod.IntegrationIR:
    if not package_dir.exists():
        raise FileNotFoundError(f"Project directory not found: {package_dir}")

    ir = ir_mod.IntegrationIR(source_platform="tibco", source_id=package_dir.name, business_name=package_dir.name)
    files = _process_files(package_dir)
    if not files:
        ir.unresolved_questions.append(
            "No *.process (BW 5) or *.bwp (BW 6) files found — nothing to migrate, or this isn't a "
            "BusinessWorks project directory. Export the complete project, not individual files."
        )
        ir_mod.score_dimension(ir, "artifacts", "red", "no process files")
        ir.complexity.rollup()
        return ir

    parsed: dict[str, list[dict]] = {}
    paths: dict[str, Path] = {}
    versions: set[str] = set()
    for f in files:
        svc = _service_name(f, package_dir)
        paths[svc] = f
        try:
            root = etree.parse(str(f)).getroot()
        except etree.XMLSyntaxError as e:
            ir.unresolved_questions.append(f"{f}: XML parse error — {e}")
            continue
        if f.suffix == ".bwp" or _local(root).lower() == "process":
            parsed[svc] = _parse_bw6(root); versions.add("BW6")
        else:
            parsed[svc] = _parse_bw5(root); versions.add("BW5")

    names = set(parsed)
    # Call graph in the shape build_consolidation expects (INVOKE steps carrying SERVICE).
    graph_steps: dict[str, list[dict]] = {}
    for svc, acts in parsed.items():
        graph_steps[svc] = []
        for a in acts:
            if a["cat"] == "call_process" and a["cfg"]["process_ref"]:
                a["resolved"] = _resolve_ref(a["cfg"]["process_ref"], names)
                graph_steps[svc].append({"type": "INVOKE", "name": a["resolved"], "attrs": {"SERVICE": a["resolved"]}})
            elif a["cat"] == "call_process":
                ir.unresolved_questions.append(f"{svc}: Call Process activity '{a['name']}' has no resolvable process reference.")

    called = {s["attrs"]["SERVICE"] for steps in graph_steps.values() for s in steps if s["attrs"]["SERVICE"] in names}
    starter_procs = sorted(s for s, acts in parsed.items() if any(a["starter"] for a in acts))
    uncalled = sorted(s for s in names if s not in called)
    entries = entry_points or sorted(set(starter_procs) | set(uncalled))
    cons = build_consolidation(graph_steps, [], entries)
    ir.consolidation = cons
    svc_map = cons.get("service_to_component", {})

    # Trigger info per integration (drives listener/audit architecture in the plan)
    for integ in cons.get("integrations", []):
        starters = [a for a in parsed.get(integ["entry_service"], []) if a["starter"]]
        st = starters[0] if starters else None
        integ["trigger_activity"] = st["type"] if st else ""
        if st is None:
            integ["trigger"] = "none (called/manual)"
            integ["is_listener"] = False
        elif st["cat"] == "starter_schedule":
            integ["trigger"], integ["is_listener"] = "schedule", False
        elif st["cat"] == "starter_file":
            integ["trigger"], integ["is_listener"] = "file", False
        else:
            integ["trigger"], integ["is_listener"] = "listener", True
    if len(cons.get("integrations", [])) == 1:
        i0 = cons["integrations"][0]
        t = {"schedule": "schedule", "file": "file", "listener": "listener"}.get(i0["trigger"], "manual")
        ir.trigger = ir_mod.Trigger(type=t, configuration={"starter": i0["trigger_activity"]})

    worst = {d: "green" for d in ("orchestration", "transformation", "connectivity", "transactions", "artifacts")}
    reasons = {d: [] for d in worst}
    seen_resources: set[str] = set()
    seen_unknown: set[str] = set()
    for svc, acts in parsed.items():
        for i, a in enumerate(acts):
            ir_type, target, dim, tier = TIBCO_MAP[a["cat"]]
            step_id = f"{svc}#{i}:{a['cat'].upper()}"
            cfg = {"tibco_activity_type": a["type"], "boomi_target": target, "source_service": svc,
                   "boomi_component": svc_map.get(svc, ""), "activity_name": a["name"]}
            if a["cfg"]["resources"]:
                cfg["resources"] = a["cfg"]["resources"]
            ir.steps.append(ir_mod.Step(id=step_id, type=ir_type, config=cfg, source_locator=f"{paths[svc]}#{a['name']}"))
            ir_mod.merge_traceability(ir, source_ref=str(paths[svc]), ir_ref=step_id)

            if a["cat"] == "call_process" and a.get("resolved"):
                cfg["calls_service"] = a["resolved"]
                cfg["calls_component"] = svc_map.get(a["resolved"], "")
                if a["resolved"] not in names:
                    ir.connections.append(ir_mod.ConnectorOperation(logical_name=a["cfg"]["process_ref"], connector="external-service-or-adapter"))
            elif a["cat"] in ("db", "messaging", "http_soap", "file", "mail"):
                ir.connections.append(ir_mod.ConnectorOperation(logical_name=f"{svc}:{a['name']}", connector=a["cat"]))
            for b in a.get("bindings", []):
                ir.mappings.append(ir_mod.Mapping(source=f"{svc}:{b['source']}", target=f"{a['name']}/{b['target']}",
                                                  functions=[b["kind"]] + ([f"for-each {b['loop']}"] if b["loop"] else []),
                                                  condition=b["condition"] or None))
            if a["cat"] in ("mapper", "parse_render") and not a.get("bindings"):
                ir.unresolved_questions.append(f"[{svc}] {a['cat']} activity '{a['name']}' has no input bindings in the export — "
                                               f"BLOCKER: no field-level mapping for this step (re-export, or supply the mapping).")
            if a.get("summary"):
                cfg["config"] = a["summary"]
            if a.get("bindings"):
                cfg["bindings"] = len(a["bindings"])
            if a["cat"] == "unknown" and a["type"] not in seen_unknown:
                seen_unknown.add(a["type"])
                ir.unresolved_questions.append(
                    f"Activity type '{a['type']}' (e.g. '{a['name']}' in {svc}) is not recognised — "
                    f"BLOCKER: describe what it does (or supply the plugin documentation) before it can be built.")
            if a["cat"] == "java":
                ir.unresolved_questions.append(f"Java activity '{a['name']}' in {svc} requires manual algorithm review — port the core algorithm.")
            if a["cat"] == "checkpoint":
                ir.unresolved_questions.append(f"Checkpoint in {svc}: Boomi has no direct equivalent; recovery must be redesigned.")
            for r in a["cfg"]["resources"]:
                if r not in seen_resources:
                    seen_resources.add(r)
                    ir.unresolved_questions.append(
                        f"Shared resource '{r}' — endpoints/credentials are not migrated; the Boomi connection will use <PLACEHOLDER_*> values.")
            if ir_mod.TIER_RANK[tier] > ir_mod.TIER_RANK[worst[dim]]:
                worst[dim] = tier
                reasons[dim] = []
            if tier == worst[dim] and tier != "green":
                reasons[dim].append(a["cat"])

    for svc in cons.get("recursive_services", []):
        worst["orchestration"] = "red"
        reasons["orchestration"] = [f"recursive process {svc}"]
    for dim, tier in worst.items():
        why = ", ".join(sorted(set(reasons[dim]))) if reasons[dim] else f"{len(parsed)} process(es) parsed, nothing notable"
        ir_mod.score_dimension(ir, dim, tier, why)

    # Global variables -> process properties; schemas -> contracts
    gvars = []
    for sv in sorted(package_dir.rglob("*.substvar")):
        gvars += re.findall(r"<(?:\w+:)?name>([^<]+)</(?:\w+:)?name>", sv.read_text(encoding="utf-8", errors="replace"))
    if gvars:
        cons["global_variables"] = sorted(set(gvars))
        ir.unresolved_questions.append(
            f"Global variables {', '.join(sorted(set(gvars))[:8])}{'…' if len(set(gvars)) > 8 else ''} → Boomi process properties; "
            f"values are environment-specific and become <PLACEHOLDER_PROCESS_PROPERTY_VALUE>.")
    for ext in ("*.xsd", "*.wsdl", "*.dtd"):
        for sf in sorted(package_dir.rglob(ext)):
            ir.contracts.append(ir_mod.DataContract(name=_service_name(sf, package_dir), format="xml", schema_ref=str(sf.relative_to(package_dir))))

    for svc in cons.get("recursive_services", []):
        if svc not in cons.get("unreachable_cycles", []):
            ir.unresolved_questions.append(f"Process '{svc}' is recursive. BLOCKER: confirm the recursion bound/termination before it can be built.")
    for svc in cons.get("unreachable_cycles", []):
        ir.unresolved_questions.append(
            f"Process '{svc}' is not reachable from any integration entry point (orphan or call cycle). "
            f"BLOCKER: confirm the real entry point (re-run with --entry) or confirm it is dead code to drop.")
    for ext, callers_ in cons.get("external_invokes", {}).items():
        ir.unresolved_questions.append(
            f"Call Process of '{ext}' (from {', '.join(callers_)}) is not in this project -- another project/library. "
            f"BLOCKER: add that project/library, or give the component ID of an existing Boomi process that replaces it.")

    cons["bw_versions"] = sorted(versions)
    cons["process_outlines"] = {svc: (acts[0].get("outline") if acts else []) for svc, acts in parsed.items()}
    ir.complexity.rollup()
    return ir


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("package_dir", type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--entry", action="append", default=None, help="Override auto-detected entry process (repeatable)")
    ap.add_argument("--outline", action="store_true", help="print each process as a step tree (transition order)")
    a = ap.parse_args()
    try:
        ir = parse_package(a.package_dir, a.entry)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(ir.to_dict(), indent=2))
        return 0
    c = ir.consolidation
    print(f"Project: {ir.source_id}  [{ir.complexity.tier.upper()}]  ({'/'.join(c.get('bw_versions', [])) or '?'})")
    print(f"  Steps: {len(ir.steps)}  Mappings: {len(ir.mappings)}  Connections: {len(ir.connections)}  Contracts: {len(ir.contracts)}")
    for dim, v in ir.complexity.dimensions.items():
        print(f"  {dim}: {v['tier']} — {v['reason']}")
    if c:
        print(f"  Consolidation: {len(c['integrations'])} integration process(es), {len(c['shared_subprocesses'])} common subprocess(es)")
        for i in c["integrations"]:
            print(f"    PROCESS {i['process']} [{i.get('trigger', '')}] <- {i['source_flow_count']} source process(es); calls: {', '.join(i['calls_shared']) or '-'}")
        for sp in c["shared_subprocesses"]:
            print(f"    SUBPROCESS {sp['process']} used by {', '.join(sp['used_by'])}")
    if a.outline:
        for svc, lines in c.get("process_outlines", {}).items():
            print(f"\n  {svc}:")
            for ln in lines or []:
                print(f"    {ln}")
    for q in ir.unresolved_questions:
        print(f"  ! {q}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
