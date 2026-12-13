"""
webmethods_parser.py — parses an IBM webMethods Integration Server package into a
common_ir.IntegrationIR, per `references/migration-mapping/celigo-webmethods-iib-mapping.md`
sections 3.1-3.4.

What it reads (checked against the IBM webMethods / Software AG documentation and the official
SoftwareAG GitHub packages):
  - one package, a folder of packages (Integration Server `instances/<i>/packages/`), a project
    repository (e.g. the official sample layout `assets/IS/Packages/<Pkg>`, or one Git repo per
    package from Local Service Development), or package ZIPs (Designer export, Deployer /
    Asset Build Environment composites `<Pkg>.zip` + `<Pkg>.acdl`). Every package found is parsed
    into ONE call graph, because the IS namespace is server-wide: a flow in a common / utility
    package called by integrations in other packages is shared logic, not a missing service.
  - System / product packages (Wm*, system_package=yes) are skipped: their services are
    built-ins (pub.*, wm.*) translated to native Boomi constructs.
  - Library code (a package other packages `require`, a package or folder named common / utils
    / shared / framework / helper / lib ...) never becomes an integration entry point on its own.

A webMethods package (see `webmethods-source/README.md`) is a directory containing:
  manifest.v3                  — XML <Values>: enabled, system_package, version, startup_services,
                                  shutdown_services, requires (package dependencies)
  ns/<namespace>/node.ndf       — element metadata (per folder/service/document type)
  ns/<namespace>/node.idf       — signature (inputs/outputs) for services
  ns/<namespace>/node.idf       — folder (interface) node
  ns/<namespace>/flow.xml       — FLOW service steps: MAP, INVOKE, BRANCH, LOOP, REPEAT (stored
                                  as <RETRY>), SEQUENCE, EXIT, TRY / CATCH / FINALLY (IS 10.3+)
  ns/<namespace>/java.frag      — marks a Java service; the source is the class
                                  code/source/<folder path>.java (one class per IS folder, one
                                  public static method per service)
  code/classes, code/jars, lib/ — compiled classes and libraries
  REST: legacy resources are folders with services named _get _post _put _patch _delete
        _default; REST v2 resources, REST API descriptors and web service descriptors are nodes
        that reference the services they expose
  Scheduled tasks are NOT in packages (IS database / Deployer isconfiguration composite); a
  startup service that calls pub.scheduler:add*Task is read as the schedule
  config/, resources/           — package config, global variables (sanitized)

This is a best-effort structural parser: webMethods' actual manifest/ndf/flow.xml formats
vary by version and by whether a package was exported via VCS checkout or Designer export.
Per the mapping document's "Important Implementation Note", validate against a real export
from the actual tenant/version before relying on this for production migrations — this
parser degrades gracefully (flags what it can't parse) rather than guessing.

Usage:
    python scripts/webmethods_parser.py path/to/PackageName --json
    python scripts/webmethods_parser.py path/to/project-or-packages-folder --outline
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import os
import re
import sys
from pathlib import Path

from lxml import etree

import common_ir as ir_mod

# flow.xml step element -> (IR step type, Boomi target pattern, dimension, tier) per mapping
# doc section 3.4. Tier here is a starting default; specific content (e.g. a Java service's
# own complexity) can push it to amber/red the same way the IIB adapter does.
FLOW_STEP_MAP = {
    "MAP": ("map", "Boomi Map / Set Properties", "transformation", "green"),
    "INVOKE": ("invoke", "Process Call or connector operation", "orchestration", "green"),
    "BRANCH": ("decision", "Decision or Route", "orchestration", "amber"),
    "LOOP": ("loop", "Document flow, Map looping, Flow Control or process loop", "orchestration", "amber"),
    "REPEAT": ("loop", "Flow Control retry loop", "transactions", "amber"),
    "TRY": ("sequence", "Try/Catch (try path)", "transactions", "green"),
    "CATCH": ("error", "Try/Catch catch path", "transactions", "green"),
    "FINALLY": ("sequence", "Shapes after the Try/Catch on both paths", "transactions", "amber"),
    "UNKNOWN": ("invoke", "Unrecognised flow step: read the source", "orchestration", "amber"),
    "SEQUENCE": ("sequence", "Try/Catch and controlled process paths", "transactions", "amber"),
    "EXIT": ("exit", "Try/Catch and controlled process paths", "transactions", "amber"),
}

# Well-known WmPublic / Wm* built-ins -> native Boomi construct (translated, not blocked).
BUILTIN_HINTS = [
    (r"^pub\.flow:debugLog$", "Notify shape (logging) — metadata only in production"),
    (r"^pub\.flow:(setResponse\d?|setResponseCode|setResponseHeaders?|setHTTPResponse)", "API response: Return Documents with the status / headers set on the listener (API Service / WSS)"),
    (r"^pub\.flow:(getTransportInfo|getHTTPRequest|getSession)", "Listener request properties (inheader / dynamic document properties)"),
    (r"^wm\.server\.", "Integration Server administration service: no Boomi equivalent — drop with reason or redesign (Boomi Platform API)"),
    (r"^pub\.flow:(getLastError|getLastFailureCaught)$", "Try/Catch message (meta.base.catcherrorsmessage)"),
    (r"^pub\.flow:(throwExceptionForRetry|throwError)$|^pub\.flow:exit", "Exception shape / connector-level retry"),
    (r"^pub\.flow:(savePipeline|restorePipeline|clearPipeline)", "Not needed in Boomi (dev/debug pipeline utility) — drop with reason"),
    (r"^pub\.(string|math|date|list|document):", "Map function / Set Properties (standard map functions)"),
    (r"^pub\.json:", "JSON Profile + Map (parse/serialise is implicit in Boomi)"),
    (r"^pub\.xml:", "XML Profile + Map (parse/serialise is implicit in Boomi)"),
    (r"^pub\.flatFile:", "Flat File Profile + Map"),
    (r"^pub\.client:(http|restClient)", "HTTP Client connector operation (preferred over REST Client)"),
    (r"^pub\.client:(soap|soapClient)", "Web Services SOAP Client connector"),
    (r"^pub\.client:(ftp|sftp)", "FTP / SFTP connector operation"),
    (r"^pub\.client:smtp", "Mail connector"),
    (r"^pub\.(jms|publish):", "JMS / Event Streams connector operation"),
    (r"^pub\.file:", "Disk V2 connector operation"),
    (r"^pub\.(art|jdbc)", "Database / adapter connector operation"),
    (r"^pub\.cache:", "Document Cache"),
    (r"^pub\.storage:", "Process property / Document Cache (state)"),
    (r"^pub\.event:|^pub\.schema:validate", "Decision + Exception (validation) / Cleanse"),
    (r"^pub\.scheduler:add\w*Task$", "Boomi process schedule on the scheduled process (set by /deploy through the ProcessSchedules API)"),
    (r"^pub\.(security|scheduler|remote):", "Platform feature — redesign (see mapping doc)"),
]


def builtin_hint(service: str) -> str | None:
    for rx, hint in BUILTIN_HINTS:
        if re.search(rx, service):
            return hint
    return None


def _parse_manifest(package_dir: Path) -> dict:
    """manifest.v3 is an XML <Values> document (Integration Server writes it; see the official
    SoftwareAG packages): enabled, system_package, version, description, startup_services /
    shutdown_services (records of <null name="folder:service"/>), requires (record of
    <value name="Package">version</value>). An old properties-style file is still read."""
    manifest_path = package_dir / "manifest.v3"
    result = {"name": package_dir.name, "dependencies": [], "requires": {}, "startup": [], "shutdown": [],
              "found": False, "enabled": True, "system": False, "version": "", "description": ""}
    if not manifest_path.exists():
        return result
    result["found"] = True
    text = manifest_path.read_text(encoding="utf-8", errors="replace")
    try:
        root = etree.fromstring(text.encode("utf-8"))
    except etree.XMLSyntaxError:
        root = None
    if root is not None and etree.QName(root).localname == "Values":
        for c in root:
            if not isinstance(c.tag, str):
                continue
            tag, name = etree.QName(c).localname, c.get("name", "")
            if tag == "value":
                v = (c.text or "").strip()
                if name == "enabled":
                    result["enabled"] = v.lower() != "no"
                elif name == "system_package":
                    result["system"] = v.lower() == "yes"
                elif name in ("version", "description"):
                    result[name] = v
            elif tag == "record" and name in ("startup_services", "shutdown_services", "requires"):
                kids = [(k.get("name", ""), (k.text or "").strip()) for k in c if isinstance(k.tag, str) and k.get("name")]
                if name == "requires":
                    result["requires"] = dict(kids)
                else:
                    result["startup" if name.startswith("startup") else "shutdown"] = [k for k, _ in kids]
        result["dependencies"] = list(result["requires"])
        return result
    # manifest.v3 is a Java properties-style file; requires= lists dependencies.
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("requires="):
            result["dependencies"] = [d.strip() for d in line.split("=", 1)[1].split(",") if d.strip()]
            result["requires"] = {d: "" for d in result["dependencies"]}
        elif line.startswith("startup="):
            result["startup"] = [s.strip() for s in line.split("=", 1)[1].split(",") if s.strip()]
        elif line.startswith("shutdown="):
            result["shutdown"] = [s.strip() for s in line.split("=", 1)[1].split(",") if s.strip()]
    return result


def _find_flow_files(package_dir: Path) -> list[Path]:
    ns_dir = package_dir / "ns"
    if not ns_dir.exists():
        return []
    return sorted(ns_dir.rglob("flow.xml"))


def _find_java_frags(package_dir: Path) -> list[Path]:
    ns_dir = package_dir / "ns"
    if not ns_dir.exists():
        return []
    return sorted(ns_dir.rglob("java.frag"))


def _find_node_ndfs(package_dir: Path) -> list[Path]:
    ns_dir = package_dir / "ns"
    if not ns_dir.exists():
        return []
    return sorted(ns_dir.rglob("node.ndf"))


def _service_name_from_ns_path(flow_path: Path, package_dir: Path) -> str:
    """webMethods canonical service names are the ns/ path with '.' separators, e.g.
    ns/com/example/orders/flow.xml -> com.example.orders."""
    try:
        rel = flow_path.relative_to(package_dir / "ns")
    except ValueError:
        return flow_path.stem
    parts = rel.parts[:-1]  # drop 'flow.xml'
    return ".".join(parts) if parts else flow_path.stem


def _clean_path(p: str) -> str:
    """Pipeline paths look like /order;2;0/lines;4;1/qty;1;0 -> order/lines[]/qty."""
    out = []
    for seg in (p or "").strip("/").split("/"):
        if not seg:
            continue
        bits = seg.split(";")
        name = bits[0]
        dim = bits[2] if len(bits) > 2 else "0"
        out.append(name + ("[]" if dim not in ("0", "") else ""))
    return "/".join(out)


def _text(el) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _mapset_value(el) -> str:
    v = next((x for x in el.iter() if etree.QName(x).localname == "value"), None)
    return (v.text or "").strip() if v is not None else _text(el)


def _parse_map(el) -> dict:
    """MAP / INVOKE-MAP content: field copies, constant sets, deletes and transformers."""
    m = {"mode": el.get("MODE", "STANDALONE"), "copies": [], "sets": [], "deletes": [], "transformers": []}
    for c in el:
        if not isinstance(c.tag, str):
            continue
        t = etree.QName(c).localname.upper()
        if t == "MAPCOPY":
            m["copies"].append({"from": _clean_path(c.get("FROM", "")), "to": _clean_path(c.get("TO", "")),
                                "condition": c.get("CONDITION") or ""})
        elif t == "MAPSET":
            val = _mapset_value(c)
            m["sets"].append({"field": _clean_path(c.get("FIELD", "")), "value": val,
                              "variables": c.get("VARIABLES") == "true",
                              "global_variables": sorted(set(re.findall(r"%([\w.\-]+)%", val)))
                              if c.get("GLOBALVARIABLES") == "true" else []})
        elif t == "MAPDELETE":
            m["deletes"].append(_clean_path(c.get("FIELD", "")))
        elif t == "MAPINVOKE":
            inner = [_parse_map(x) for x in c if isinstance(x.tag, str) and etree.QName(x).localname.upper() == "MAP"]
            m["transformers"].append({"service": c.get("SERVICE", ""),
                                      "inputs": [cp for x in inner if x["mode"] == "INPUT" for cp in x["copies"]],
                                      "outputs": [cp for x in inner if x["mode"] == "OUTPUT" for cp in x["copies"]]})
    return m


STEP_TAGS = (set(FLOW_STEP_MAP) - {"UNKNOWN"}) | {"MAPINVOKE", "RETRY"}
CONTAINERS = {"BRANCH", "LOOP", "REPEAT", "SEQUENCE", "TRY", "CATCH", "FINALLY"}
# Elements inside steps that are data, not steps.
NOT_STEPS = {"COMMENT", "MAPSOURCE", "MAPTARGET", "MAPCOPY", "MAPSET", "MAPDELETE", "DATA", "V", "B",
             "RECORD", "ARRAY", "VALUE", "VALUES", "NULL", "NUMBER", "BOOLEAN"}


def _parse_flow_xml(flow_path: Path) -> list[dict]:
    """Parse a flow.xml into a FLAT list in execution (document) order, each step carrying its
    structure: depth, parent container, branch label / condition, comment, disabled flag and
    the full MAP content (copies / sets / deletes / transformers), plus an INVOKE's input and
    output pipeline maps. The flat list feeds the call graph; `outline` turns it back into a
    readable tree for the blueprint."""
    try:
        tree = etree.parse(str(flow_path))
    except etree.XMLSyntaxError as e:
        return [{"type": "PARSE_ERROR", "detail": str(e)}]
    steps: list[dict] = []

    def walk(el, depth: int, parent: str, label: str, disabled: bool):
        for c in el:
            if not isinstance(c.tag, str):
                continue
            tag = etree.QName(c).localname.upper()
            if tag == "RETRY":                     # the REPEAT step is stored as <RETRY>
                tag = "REPEAT"
            if tag == "SEQUENCE" and (c.get("FORM") or "").upper() in ("TRY", "CATCH", "FINALLY"):
                tag = c.get("FORM").upper()
            unknown = tag not in STEP_TAGS and tag not in NOT_STEPS and tag.isupper()
            if tag not in STEP_TAGS and not unknown:
                continue
            dis = disabled or c.get("DISABLED") == "true"
            st = {"type": "UNKNOWN" if unknown else "INVOKE" if tag == "MAPINVOKE" else tag,
                  "name": c.get("NAME") or c.get("SERVICE") or tag, "tag": tag,
                  "attrs": dict(c.attrib), "depth": depth, "parent": parent, "label": label,
                  "comment": _text(c.find("COMMENT")), "disabled": dis}
            if tag == "MAP":
                st["map"] = _parse_map(c)
            elif tag in ("INVOKE", "MAPINVOKE"):
                st["service"] = c.get("SERVICE", "")
                st["input_map"] = next((_parse_map(x) for x in c if isinstance(x.tag, str)
                                        and etree.QName(x).localname.upper() == "MAP" and x.get("MODE") == "INPUT"), None)
                st["output_map"] = next((_parse_map(x) for x in c if isinstance(x.tag, str)
                                         and etree.QName(x).localname.upper() == "MAP" and x.get("MODE") == "OUTPUT"), None)
                hint = builtin_hint(c.get("SERVICE", ""))
                if hint:
                    st["builtin"] = hint
            elif tag == "BRANCH":
                st["switch"] = _clean_path(c.get("SWITCH", ""))
                st["label_expressions"] = c.get("LABELEXPRESSIONS") == "true"
            elif tag == "LOOP":
                st["in_array"] = _clean_path(c.get("IN-ARRAY", "")); st["out_array"] = _clean_path(c.get("OUT-ARRAY", ""))
            elif tag == "REPEAT":
                st["count"] = c.get("COUNT", ""); st["back_off"] = c.get("BACK-OFF", "")
                st["repeat_on"] = c.get("LOOP-ON") or c.get("REPEAT-ON", "")
            elif tag == "CATCH":
                st["failures"] = c.get("FAILURES") or c.get("EXCEPTIONS") or ""
            elif tag == "SEQUENCE":
                st["exit_on"] = c.get("EXIT-ON", "FAILURE")
            elif tag == "EXIT":
                st["exit_from"] = c.get("FROM", ""); st["signal"] = c.get("SIGNAL", ""); st["message"] = c.get("FAILURE-MESSAGE", "")
            steps.append(st)
            if tag in CONTAINERS or unknown:
                child_label = label
                walk(c, depth + 1, f"{tag}:{st['name']}", child_label, dis)
            if tag == "MAP":
                # transformers inside a MAP are calls too (call graph) — record them as INVOKE children
                for tr in st["map"]["transformers"]:
                    steps.append({"type": "INVOKE", "name": tr["service"], "attrs": {"SERVICE": tr["service"]},
                                  "service": tr["service"], "depth": depth + 1, "parent": "MAP-transformer",
                                  "label": label, "comment": "", "disabled": dis, "transformer": True,
                                  **({"builtin": builtin_hint(tr["service"])} if builtin_hint(tr["service"]) else {})})

    root = tree.getroot()
    walk(root, 0, "", "", False)
    # children of a BRANCH are labelled by their own NAME (the case value / expression)
    for i, st in enumerate(steps):
        if st["parent"].startswith("BRANCH:") and st["depth"] > 0:
            st["label"] = st["name"] if st["type"] == "SEQUENCE" else st["label"]
    return steps


def outline(steps: list[dict]) -> list[str]:
    """Readable pseudo-code tree of one FLOW service (for /analyze and the blueprint)."""
    lines = []
    for st in steps:
        if st.get("type") == "PARSE_ERROR":
            continue
        ind = "  " * st["depth"]
        dis = " [DISABLED]" if st.get("disabled") else ""
        t = st["type"]
        if t == "MAP":
            m = st["map"]
            desc = f"MAP {len(m['copies'])} copy, {len(m['sets'])} set, {len(m['deletes'])} drop, {len(m['transformers'])} transformer"
        elif t == "INVOKE":
            desc = f"{'TRANSFORMER' if st.get('transformer') else 'INVOKE'} {st.get('service')}" + (f"  → {st['builtin']}" if st.get("builtin") else "")
        elif t == "BRANCH":
            desc = f"BRANCH on {st.get('switch') or '(label expressions)'}"
        elif t == "LOOP":
            desc = f"LOOP over {st.get('in_array')}" + (f" → {st['out_array']}" if st.get("out_array") else "")
        elif t == "REPEAT":
            desc = f"REPEAT {st.get('count') or '∞'}x on {st.get('repeat_on')} (back-off {st.get('back_off') or 0}s)"
        elif t == "SEQUENCE":
            desc = f"SEQUENCE{(' [' + st['name'] + ']') if st['name'] != 'SEQUENCE' else ''} exit-on {st.get('exit_on')}"
        elif t == "EXIT":
            desc = f"EXIT {st.get('exit_from')} signal {st.get('signal')}" + (f": {st['message']}" if st.get("message") else "")
        elif t in ("TRY", "FINALLY"):
            desc = t
        elif t == "CATCH":
            desc = "CATCH" + (f" {st['failures']}" if st.get("failures") else "")
        elif t == "UNKNOWN":
            desc = f"<{st.get('tag')}> (step type not recognised; its children are listed)"
        else:
            desc = t
        cm = f"   // {st['comment']}" if st.get("comment") else ""
        lines.append(f"{ind}- {desc}{dis}{cm}")
    return lines


def _parse_ndf(path: Path) -> dict:
    """node.ndf -> {'values': {name: text} (top level), 'fields': [...], 'refs': [strings]}.
    Formats vary by IS version; anything not found is simply absent (never invented)."""
    try:
        root = etree.parse(str(path)).getroot()
    except etree.XMLSyntaxError:
        return {"values": {}, "fields": [], "refs": [], "error": True}
    vals = {}
    for c in root:
        if isinstance(c.tag, str) and etree.QName(c).localname == "value" and c.get("name"):
            vals[c.get("name")] = (c.text or "").strip()

    def fields_of(el, prefix=""):
        out = []
        for arr in el:
            if not (isinstance(arr.tag, str) and etree.QName(arr).localname == "array" and arr.get("name") == "rec_fields"):
                continue
            for rec in arr:
                if not isinstance(rec.tag, str):
                    continue
                fv = {x.get("name"): (x.text or "").strip() for x in rec if isinstance(x.tag, str)
                      and etree.QName(x).localname == "value"}
                nm = fv.get("field_name")
                if not nm:
                    continue
                full = f"{prefix}{nm}"
                out.append({"name": full, "type": fv.get("field_type", ""), "dim": fv.get("field_dim", "0"),
                            "optional": fv.get("field_opt", "") == "true", "ref": fv.get("rec_ref", "")})
                out += fields_of(rec, full + "/")
        return out

    fields = fields_of(root)
    sig = {}
    for rec in root.iter():
        if isinstance(rec.tag, str) and etree.QName(rec).localname == "record" and rec.get("name") in ("sig_in", "sig_out"):
            sig[rec.get("name")] = fields_of(rec)
    refs = sorted({(x.text or "").strip() for x in root.iter() if isinstance(x.tag, str)
                   and etree.QName(x).localname == "value" and re.fullmatch(r"[\w.]+:[\w]+", (x.text or "").strip())})
    return {"values": vals, "fields": fields, "sig": sig, "refs": refs}


def _ns_name(path: Path, package_dir: Path) -> str:
    """ns/com/acme/orders/createOrder/node.ndf -> com.acme.orders:createOrder"""
    rel = path.relative_to(package_dir / "ns").parts[:-1]
    if not rel:
        return path.stem
    return ".".join(rel[:-1]) + ":" + rel[-1] if len(rel) > 1 else rel[0]


def classify_node(ndf: dict, folder: Path) -> str:
    """flow | java | adapter | document | trigger | wsd | connection | spec | folder | unknown"""
    v = {k: x.lower() for k, x in ndf["values"].items()}
    svc, node, sub = v.get("svc_type", ""), v.get("node_type", ""), v.get("node_subtype", "")
    blob = " ".join([svc, node, sub, v.get("adaptertypename", ""), v.get("adapterTypeName".lower(), "")])
    if (folder / "flow.xml").exists() or svc == "flow":
        return "flow"
    if (folder / "java.frag").exists() or svc == "java":
        return "java"
    if svc == "xslt":
        return "xslt"
    if "notification" in blob:
        return "notification"
    if "trigger" in blob:
        return "trigger"
    if "adapter" in blob or "adapterTypeName" in ndf["values"] or any(k.lower().startswith("adapter") for k in ndf["values"]):
        return "connection" if "connection" in blob else "adapter"
    if "webservice" in blob or "wsd" in blob or "ws_desc" in blob:
        return "wsd"
    if re.search(r"rest(v2|resource|api|_?descriptor)|\brad\b|openapi|swagger", blob):
        return "rest"
    if node == "record" or (ndf["fields"] and not svc):
        return "document"
    if "spec" in svc or "spec" in node:
        return "spec"
    if node in ("interface", "folder") or not v:
        return "folder"
    return "unknown"


def _normalize_service_ref(ref: str) -> str:
    """webMethods INVOKE SERVICE refs look like 'com.example.orders:standardHandler';
    canonical names here are the ns path with '.' separators, so ':' becomes '.'."""
    return ref.strip().replace(":", ".").replace("/", ".")


def _boomi_name(service: str, shared: bool = False) -> str:
    """Integration main processes are MAIN_<name>; common subprocesses are Common_<name>."""
    base = re.sub(r"[^A-Za-z0-9_]", "_", service)
    return f"Common_{base}" if shared else f"MAIN_{base}"


def _pascal(text: str) -> str:
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z]|[^A-Za-z]|$)|[A-Z]?[a-z]+|[A-Z]+|[0-9]+", text)
    return "".join(p[:1].upper() + p[1:] for p in parts) or "Unnamed"


def short_names(services) -> dict[str, str]:
    """Readable, unique Boomi names: the last name segment in PascalCase
    (com.acme.orders:createOrder -> CreateOrder), widened with parent segments only where
    two services would otherwise collide (OrdersCreate vs ShippingCreate)."""
    segs = {s: [x for x in re.split(r"[.:/]", s) if x] for s in services}
    # A REST resource service (_get, _post, ...) is named after its resource folder: OrdersGet.
    depth = {s: 2 if len(segs[s]) > 1 and segs[s][-1] in REST_METHOD else 1 for s in services}
    while True:
        cur = {s: "".join(_pascal(x) for x in segs[s][-depth[s]:]) for s in services}
        clash = {v for v in cur.values() if list(cur.values()).count(v) > 1}
        if not clash:
            return cur
        progressed = False
        for s in services:
            if cur[s] in clash and depth[s] < len(segs[s]):
                depth[s] += 1; progressed = True
        if not progressed:
            return {s: f"{v}_{i}" if v in clash else v for i, (s, v) in enumerate(cur.items(), 1)}


def build_consolidation(services: dict[str, list[dict]], startup: list[str],
                        entry_override: list[str] | None = None,
                        leaf_services: dict[str, str] | None = None,
                        extra_entries: list[str] | None = None,
                        non_entry: set[str] | None = None) -> dict:
    """Plan the Boomi shape of a package: ONE process per integration entry point, with
    single-use callee flows inlined ("as is") and flows used by 2+ integrations promoted to
    common subprocesses. `services` maps canonical service name -> parsed flow steps.
    Pure analysis: no guessing -- recursion and unresolved invokes are flagged."""
    leaf = dict(leaf_services or {})          # adapter / java / other non-flow services: svc -> kind
    names = set(services) | set(leaf)
    short = short_names(names)

    def bname(svc: str, shared: bool = False) -> str:
        return f"Common_{short[svc]}" if shared else f"MAIN_{short[svc]}"

    calls: dict[str, list[str]] = {n: [] for n in names}
    external: dict[str, set[str]] = {}
    for n, steps in services.items():
        for st in steps:
            if st.get("type") not in ("INVOKE", "MAPINVOKE") or st.get("disabled"):
                continue
            ref = st.get("attrs", {}).get("SERVICE") or st.get("name", "")
            target = _normalize_service_ref(ref)
            if target in names:
                if target not in calls[n]:
                    calls[n].append(target)
            else:
                external.setdefault(ref, set()).add(n)

    callers: dict[str, set[str]] = {n: set() for n in names}
    for n, cs in calls.items():
        for c in cs:
            callers[c].add(n)

    def reach(start: str) -> set[str]:
        seen, stack = set(), list(calls[start])
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            stack.extend(calls[x])
        return seen

    reach_cache = {n: reach(n) for n in names}
    cyclic = sorted(n for n in names if n in reach_cache[n])

    startup_norm = {_normalize_service_ref(x) for x in startup}
    if entry_override:
        entries = sorted(e for e in (_normalize_service_ref(x) for x in entry_override) if e in names)
    else:
        # Roots: FLOW services nothing in the package calls, startup services, and services
        # started by a trigger / web-service provider. Leaf services (adapter/java) never are.
        # Library services (common / utility packages and folders) are never roots by themselves.
        extra = {_normalize_service_ref(x) for x in (extra_entries or [])}
        lib = set(non_entry or ())
        entries = sorted(n for n in names if (n in services and not callers[n] and n not in lib)
                         or n in startup_norm or n in extra)
    # A cycle with no outside caller has no root -- surface it rather than drop it.
    covered = set(entries)
    for e in entries:
        covered |= reach_cache[e]
    orphan_cycles = sorted(n for n in names if n not in covered)
    unused_library = sorted(n for n in orphan_cycles if n in set(non_entry or ()) and n not in cyclic)
    orphan_cycles = [n for n in orphan_cycles if n not in unused_library]

    used_by: dict[str, set[str]] = {n: set() for n in names}
    for e in entries:
        for r in reach_cache[e]:
            if r != e:
                used_by[r].add(e)

    entry_set = set(entries)
    shared = {n for n in names if n not in leaf and n not in entry_set and n not in orphan_cycles
              and (len(used_by[n]) >= 2 or n in cyclic)}
    orphan_cycles = [n for n in orphan_cycles if n not in leaf]
    # A shared flow whose only caller is another shared flow rides inside that flow's subprocess.
    folded_into: dict[str, str] = {}
    changed = True
    while changed:
        changed = False
        for n in sorted(shared):
            if n in folded_into or n in cyclic:
                continue
            cs = callers[n]
            if len(cs) == 1:
                (only,) = tuple(cs)
                if only in shared:
                    folded_into[n] = only
                    changed = True
    sub_roots = sorted(n for n in shared if n not in folded_into)

    def owner_component(svc: str, entry: str | None = None) -> str:
        while svc in folded_into:
            svc = folded_into[svc]
        return svc

    def component_for(svc: str) -> str:
        if svc in entry_set:
            return bname(svc)
        if svc in shared:
            return bname(owner_component(svc), shared=True)
        return ""  # inlined into its integration

    def direct_shared_calls(members: set[str], own: str) -> list[str]:
        out = []
        for m in sorted(members):
            for c in calls[m]:
                comp = component_for(c) if c in shared else ""
                if comp and comp != own and comp not in out:
                    out.append(comp)
        return out

    integrations = []
    for e in entries:
        inlined = sorted(r for r in reach_cache[e] if r not in shared and r not in entry_set and r not in leaf)
        # entry points reachable from another entry stay their own process; note, don't inline
        integrations.append({
            "process": bname(e),
            "entry_service": e,
            "kind": "startup" if e in startup_norm else "integration",
            "inlined_services": inlined,
            "calls_shared": direct_shared_calls({e, *inlined}, bname(e)),
            "source_flow_count": 1 + len(inlined),
            "uses_leaf_services": sorted(r for r in reach_cache[e] if r in leaf),
        })

    shared_out = []
    for r in sub_roots:
        members = {r} | {k for k, v in folded_into.items() if owner_component(k) == r}
        shared_out.append({
            "process": bname(r, shared=True),
            "service": r,
            "folded_services": sorted(members - {r}),
            "used_by": sorted(bname(u) for u in used_by[r]),
            "calls_shared": direct_shared_calls(members, bname(r, shared=True)),
            "recursive": r in cyclic,
        })

    # Build order: shared subprocesses first (dependencies), then integrations.
    order, done = [], set()
    pending = {x["process"]: x for x in shared_out}
    while pending:
        progressed = False
        for nm, x in sorted(pending.items()):
            if all(d in done or d not in pending for d in x["calls_shared"]):
                order.append(nm); done.add(nm); del pending[nm]; progressed = True
                break
        if not progressed:  # shared-to-shared cycle: keep deterministic, flagged below
            nm = sorted(pending)[0]
            order.append(nm); done.add(nm); del pending[nm]
    order += [i["process"] for i in integrations]

    service_map = {}
    for n in sorted(names):
        if n in entry_set:
            service_map[n] = bname(n)
        elif n in shared:
            service_map[n] = component_for(n)
        else:
            owners = sorted(bname(e) for e in entries if n in reach_cache[e])
            service_map[n] = owners[0] if len(owners) == 1 else ("" if owners else "(orphan)")

    return {
        "rule": "one Boomi process per integration entry point; shared flows -> common subprocesses",
        "entry_points": entries,
        "integrations": integrations,
        "shared_subprocesses": shared_out,
        "service_to_component": service_map,
        "generation_order": order,
        "recursive_services": cyclic,
        "unreachable_cycles": orphan_cycles,
        "external_invokes": {k: sorted(v) for k, v in sorted(external.items())},
        "unused_library": unused_library,
        "leaf_services": {n: {"kind": k, "used_by": sorted(bname(e) for e in entries if n in reach_cache[e])}
                          for n, k in sorted(leaf.items())},
    }


# ------------------------------------------------------------------ project / package discovery
# Product and system packages: their services are built-ins (pub.*, wm.*), never migrated.
WM_SYSTEM = re.compile(r"^Wm[A-Z]\w*$")
LIB_PACKAGE = re.compile(r"(?i)common|util|shared|framework|fwk|helper|foundation|toolkit|library|^core|core$|^lib|lib$|base$")
LIB_FOLDER = {"common", "commons", "util", "utils", "utility", "utilities", "shared", "framework", "fwk", "lib",
              "libs", "library", "helper", "helpers", "tools", "toolkit", "foundation", "core"}
REST_METHOD = {"_get": "GET", "_post": "POST", "_put": "PUT", "_patch": "PATCH", "_delete": "DELETE", "_default": "ANY"}
HANDLER_NAME = re.compile(r"(?i)(error|exception|fault|failure).*(handl|log|notif|report|process)|(handl|log|report)\w*(error|exception)"
                          r"|^(handleError|logError|errorHandler|exceptionHandler)$")
AUDIT_NAME = re.compile(r"(?i)audit|^(log|trace)(start|end|step|message|transaction|txn)?$|transactionlog|tracking")
SKIP_DIRS = {".git", ".svn", ".hg", "node_modules", "target", ".settings", ".metadata", "bin", "build", "ns", "code"}


def _is_package_dir(d: Path) -> bool:
    return (d / "manifest.v3").is_file() or ((d / "ns").is_dir() and any((d / "ns").rglob("node.*")))


def _unpack_package_zips(root: Path, notes: list[str]) -> list[Path]:
    """Package ZIPs (Designer 'Export package', Deployer / Asset Build Environment composites
    <Package>.zip next to <Package>.acdl): unpack those that hold a manifest.v3 into
    .migration-staging/_wm_unpacked/<root>/<zip>/. Other zips are listed, not opened."""
    import zipfile
    from tibco_parser import _safe_extract   # same path-traversal guard as the TIBCO parser
    vcs = {".git", ".svn", ".hg", "node_modules"}
    zips = [root] if root.is_file() else sorted(z for z in root.rglob("*.zip") if not any(p in vcs for p in z.parts))
    out = []
    staging = Path(__file__).resolve().parent.parent / ".migration-staging" / "_wm_unpacked" / (root.stem if root.is_file() else root.name)
    for z in zips:
        try:
            with zipfile.ZipFile(z) as zf:
                names = zf.namelist()
                if z.stem.lower() == "isconfiguration" or not any(n.rsplit("/", 1)[-1] == "manifest.v3" for n in names):
                    notes.append(f"{z.name}: " + ("IS administrative-assets composite (scheduler tasks, ports, JDBC pools, ...): "
                                 "not parsed; use it to confirm how entry services are started" if z.stem.lower() == "isconfiguration"
                                 else "not a package archive (no manifest.v3): not parsed"))
                    continue
                dest = staging / z.stem
                _safe_extract(zf, dest)
                out.append(dest)
                notes.append(f"Unpacked package archive {z.name}")
        except (zipfile.BadZipFile, OSError):
            notes.append(f"{z.name}: could not be opened as a zip")
    return out


def discover_packages(root: Path, notes: list[str]) -> list[Path]:
    """Every package under `root`: the folder itself, an IS packages folder, a project repo
    (e.g. assets/IS/Packages/<Pkg>, one Git repo per package) or package ZIPs. A package
    folder's own ns/ and code/ are never searched for further packages."""
    found: list[Path] = []
    if root.is_file():
        return [p for d in _unpack_package_zips(root, notes) for p in discover_packages(d, notes)]
    if _is_package_dir(root):
        return [root]
    for dirpath, dirnames, _ in os.walk(root):
        d = Path(dirpath)
        if len(d.relative_to(root).parts) > 8:
            dirnames[:] = []
            continue
        if d != root and _is_package_dir(d):
            found.append(d)
            dirnames[:] = []
            continue
        dirnames[:] = sorted(x for x in dirnames if x not in SKIP_DIRS and not x.startswith("."))
    for d in _unpack_package_zips(root, notes):
        found += [d] if _is_package_dir(d) else [p for p in d.iterdir() if p.is_dir() and _is_package_dir(p)]
    acdl = sorted(root.rglob("*.acdl"))
    if acdl:
        notes.append(f"Deployer / Asset Build Environment descriptors: {', '.join(a.name for a in acdl[:8])} "
                     f"(composites; the package ZIPs next to them are what is parsed)")
    tests = sorted({p.parent.parent.parent for p in root.rglob("resources/test/setup/*.xml")})
    if tests:
        notes.append(f"webMethods test projects (WmTestSuite): {', '.join(t.name for t in tests[:8])} - not migrated; "
                     f"their test data can seed /unittest")
    # de-duplicate by package name (a zip and its unpacked folder, two copies): keep the first
    seen, uniq = set(), []
    for p in found:
        if p.name not in seen:
            seen.add(p.name); uniq.append(p)
        else:
            notes.append(f"Duplicate package '{p.name}' at {p} ignored (first copy used)")
    return uniq


def _java_sources(pkg_dir: Path) -> dict[str, dict]:
    """code/source/<folder path>.java -> {folder: {file, methods, imports}}. A Java service is a
    public static method of the class named after its IS folder."""
    out = {}
    src = pkg_dir / "code" / "source"
    if src.is_dir():
        for f in sorted(src.rglob("*.java")):
            folder = ".".join(f.relative_to(src).with_suffix("").parts)
            txt = f.read_text(encoding="utf-8", errors="replace")
            out[folder] = {"file": str(f.relative_to(pkg_dir)),
                           "methods": re.findall(r"public\s+static\s+(?:final\s+)?void\s+(\w+)\s*\(\s*IData\s+\w+\s*\)", txt),
                           "imports": re.findall(r"^\s*import\s+(?:static\s+)?([\w.]+)", txt, re.M)}
    return out


def parse_package(package_dir: Path, entry_points: list[str] | None = None) -> ir_mod.IntegrationIR:
    """Parse one package, a folder of packages, a project repository or package ZIP(s) into one IR."""
    if not package_dir.exists():
        raise FileNotFoundError(f"Package directory not found: {package_dir}")
    from tibco_parser import JAVA_TECH          # import-to-system table shared with the TIBCO parser
    notes: list[str] = []
    ir = ir_mod.IntegrationIR(source_platform="webmethods", source_id=package_dir.stem if package_dir.is_file() else package_dir.name,
                              business_name=package_dir.name)
    all_pkgs = discover_packages(package_dir, notes)
    manifests = {p.name: _parse_manifest(p) for p in all_pkgs}
    system = sorted(n for n, m in manifests.items() if m["system"] or WM_SYSTEM.match(n))
    disabled = sorted(n for n, m in manifests.items() if not m["enabled"] and n not in system)
    pkgs = [p for p in all_pkgs if p.name not in system]
    if system:
        notes.append(f"System / product package(s) skipped: {', '.join(system)} (their services are built-ins)")
    if disabled:
        ir.unresolved_questions.append(f"Package(s) {', '.join(disabled)} are disabled in manifest.v3 — parsed anyway; "
                                       f"confirm they are still in use, or drop them.")
    if not pkgs:
        ir.unresolved_questions.append("No ns/ folder — nothing to migrate, or this isn't a webMethods package directory "
                                       "(expected <Package>/manifest.v3 and ns/<folder>/<service>/node.ndf, a folder of "
                                       "packages, or package ZIPs).")
        ir_mod.score_dimension(ir, "artifacts", "red", "no package found")
        ir.complexity.rollup()
        ir.consolidation = {"packages": {}, "notes": notes}
        return ir
    for p in pkgs:
        if not manifests[p.name]["found"]:
            ir.unresolved_questions.append(
                f"manifest.v3 not found in package '{p.name}' — dependency/startup/shutdown info unavailable; "
                "confirm this is a complete package export, not a partial file selection.")
            ir_mod.score_dimension(ir, "artifacts", "red", "manifest.v3 missing")

    # Library packages: required by another provided package, or named like one.
    present = {p.name for p in pkgs}
    required_by: dict[str, list[str]] = {}
    for n, m in manifests.items():
        for dep in m["dependencies"]:
            required_by.setdefault(dep, []).append(n)
    library_pkgs = {n for n in present if (n in required_by and set(required_by[n]) & present) or LIB_PACKAGE.search(n)}
    for n in sorted(present):
        missing = [d for d in manifests[n]["dependencies"] if d not in present and not WM_SYSTEM.match(d)]
        if missing:
            ir.unresolved_questions.append(
                f"Package '{n}' requires package(s) {', '.join(missing)} (manifest.v3), which are not in the source folder. "
                f"Add them: services invoked from them are otherwise not in this package.")

    # ---- inventory every node of every package: flow / java / adapter / document / trigger / wsd / rest / connection
    nodes: dict[str, dict] = {}
    java_src: dict[str, dict] = {}
    startup: list[str] = []
    for p in pkgs:
        startup += manifests[p.name]["startup"]
        ns = p / "ns"
        if not ns.is_dir():
            ir.unresolved_questions.append(f"Package '{p.name}' has no ns/ folder — nothing to migrate in it.")
            continue
        java_src.update({k: {**v, "package": p.name} for k, v in _java_sources(p).items()})
        for folder in sorted({x.parent for x in ns.rglob("node.ndf")} | {x.parent for x in ns.rglob("flow.xml")}):
            name = _service_name_from_ns_path(folder / "node.ndf", p)
            ndf = _parse_ndf(folder / "node.ndf") if (folder / "node.ndf").exists() else {"values": {}, "fields": [], "sig": {}, "refs": []}
            kind = classify_node(ndf, folder)
            if name in nodes:
                ir.unresolved_questions.append(f"'{name}' is defined in both {nodes[name]['package']} and {p.name} — the IS "
                                               f"namespace is server-wide; only one can load. The first is used.")
                continue
            segs = name.split(".")
            nodes[name] = {"kind": kind, "ndf": ndf, "folder": folder, "package": p.name,
                           "library": p.name in library_pkgs or any(s.lower() in LIB_FOLDER for s in segs[:-1])}
    by_kind: dict[str, list[str]] = {}
    for n, d in nodes.items():
        by_kind.setdefault(d["kind"], []).append(n)

    service_steps: dict[str, list[dict]] = {}
    for n in by_kind.get("flow", []):
        fx = nodes[n]["folder"] / "flow.xml"
        steps = _parse_flow_xml(fx) if fx.exists() else []
        errs = [x for x in steps if x["type"] == "PARSE_ERROR"]
        if errs:
            ir.unresolved_questions.append(f"{fx}: XML parse error — {errs[0]['detail']}")
        service_steps[n] = [x for x in steps if x["type"] != "PARSE_ERROR"]
    leaf = {n: d["kind"] for n, d in nodes.items() if d["kind"] in ("java", "adapter", "xslt")}

    # ---- what starts an integration: triggers, web-service / REST descriptors, legacy REST
    # folders (_get, _post, ...), startup services, and schedules registered by pub.scheduler.
    trigger_targets: dict[str, str] = {}
    for t_ in by_kind.get("trigger", []) + by_kind.get("wsd", []) + by_kind.get("rest", []):
        kind = nodes[t_]["kind"]
        for ref in nodes[t_]["ndf"]["refs"]:
            tgt = _normalize_service_ref(ref)
            if tgt in service_steps or tgt in leaf:
                trigger_targets[tgt] = {"trigger": f"listener (messaging trigger {t_})", "wsd": f"api — SOAP web service ({t_})",
                                        "rest": f"api — REST ({t_})"}[kind]
    for n in service_steps:
        last = n.rsplit(".", 1)[-1]
        if last in REST_METHOD:
            path = "/rest/" + "/".join(n.split(".")[:-1])
            trigger_targets.setdefault(n, f"api — REST {REST_METHOD[last]} {path}")
    # A service that sets its own HTTP response is invoked over HTTP (/invoke/<folder>/<service>):
    # inferred, and said so.
    http_svcs = {n for n, steps in service_steps.items() for st in steps if st.get("type") == "INVOKE"
                 and re.match(r"pub\.flow:(setResponse\d?|setResponseCode|setResponseHeaders?|setHTTPResponse)$", st.get("service", ""))}
    schedules: dict[str, str] = {}
    for svc, steps in service_steps.items():
        for st in steps:
            if st.get("type") == "INVOKE" and re.match(r"pub\.scheduler:add(Repeating|Complex|OneTime)Task", st.get("service", "")):
                sets = {s_["field"].rsplit("/", 1)[-1]: s_["value"] for s_ in ((st.get("input_map") or {}).get("sets") or [])}
                tgt = _normalize_service_ref(sets.get("service", ""))
                every = sets.get("interval")
                desc = (f"schedule — every {every} s" if every else "schedule — " + st["service"].split(":")[1]) + f" (registered by {svc})"
                if tgt:
                    schedules[tgt] = desc
    for tgt, desc in schedules.items():
        if tgt in service_steps or tgt in leaf:
            trigger_targets.setdefault(tgt, desc)
    # A startup service that only registers schedules is replaced by the Boomi schedule itself.
    registrars = {n for n, steps in service_steps.items()
                  if steps and all(st.get("type") == "INVOKE" and re.match(r"pub\.scheduler:add\w*Task$", st.get("service", ""))
                                   for st in steps if st.get("type") != "MAP")
                  and any(re.match(r"pub\.scheduler:add\w*Task$", st.get("service", "")) for st in steps)}
    startup = [s for s in startup if _normalize_service_ref(s) not in registrars]

    non_entry = ({n for n, d in nodes.items() if d["library"]} | registrars) - set(trigger_targets) - {_normalize_service_ref(s) for s in startup}
    consolidation = build_consolidation(service_steps, startup, entry_points, leaf_services=leaf,
                                        extra_entries=list(trigger_targets), non_entry=non_entry) if service_steps else {}
    ir.consolidation = consolidation
    svc_map = consolidation.get("service_to_component", {})
    for integ in consolidation.get("integrations", []):
        e = integ["entry_service"]
        integ["package"] = nodes.get(e, {}).get("package", "")
        if e not in trigger_targets and integ["kind"] != "startup" and ({e, *integ["inlined_services"]} & http_svcs):
            folder, _, svc_ = e.rpartition(".")
            trigger_targets[e] = (f"api — HTTP /invoke/{folder.replace('.', '/')}/{svc_} "
                                  f"(inferred: it sets the HTTP response; confirm the path)")
        integ["trigger"] = (trigger_targets[e] if e in trigger_targets else "schedule/startup" if integ["kind"] == "startup"
                            else "unknown — called externally, scheduled or exposed; confirm")
        integ["trigger_source"] = trigger_targets.get(e, "")
        integ["is_listener"] = e in trigger_targets and not trigger_targets[e].startswith("schedule")
        if e not in trigger_targets and integ["kind"] != "startup":
            ir.unresolved_questions.append(
                f"[{e}] Trigger not specified in the package — no trigger, web-service / REST descriptor or REST resource "
                f"references this entry service, it isn't a startup service and no startup service schedules it. "
                f"IS scheduled tasks are not stored in packages (IS database / Deployer isconfiguration composite): "
                f"state how it is started (scheduler task, REST/SOAP exposure, messaging trigger, called by another package).")
    consolidation["service_outlines"] = {n: outline(st) for n, st in service_steps.items()}
    consolidation["node_inventory"] = {k: sorted(v) for k, v in sorted(by_kind.items())}
    consolidation["packages"] = {n: {"version": manifests[n]["version"], "requires": manifests[n]["requires"],
                                     "startup": manifests[n]["startup"], "shutdown": manifests[n]["shutdown"],
                                     "library": n in library_pkgs, "required_by": sorted(set(required_by.get(n, [])) & present),
                                     "path": str(next(p for p in pkgs if p.name == n))} for n in sorted(present)}
    consolidation["library_services"] = sorted(n for n, d in nodes.items() if d["library"])
    consolidation["schedules"] = schedules
    consolidation["schedule_registrars"] = sorted(registrars)
    consolidation["notes"] = notes

    worst = {"orchestration": "green", "transactions": "green", "transformation": "green", "connectivity": "green"}
    why: dict[str, set] = {k: set() for k in worst}

    def bump(dim, tier, reason):
        if ir_mod.TIER_RANK[tier] > ir_mod.TIER_RANK[worst[dim]]:
            worst[dim] = tier; why[dim] = set()
        if tier == worst[dim] and tier != "green":
            why[dim].add(reason)

    global_vars: dict[str, set] = {}
    unknown_tags: dict[str, set] = {}
    for svc, steps in service_steps.items():
        fx = nodes[svc]["folder"] / "flow.xml"
        for i, st in enumerate(steps):
            t = st["type"]
            step_type, target, dim, tier = FLOW_STEP_MAP.get(t, FLOW_STEP_MAP["INVOKE"])
            cfg = {"webmethods_step": t, "boomi_target": st.get("builtin") or target, "source_service": svc,
                   "boomi_component": svc_map.get(svc, ""), "depth": st["depth"], "parent": st["parent"],
                   "label": st["label"], "comment": st["comment"], "disabled": st["disabled"], "package": nodes[svc]["package"]}
            for k in ("switch", "in_array", "out_array", "count", "repeat_on", "back_off", "exit_on", "exit_from", "signal", "message", "failures"):
                if st.get(k):
                    cfg[k] = st[k]
            sid = f"{svc}#{i}:{t}"
            if st["disabled"]:
                cfg["boomi_target"] = "Disabled in source — not migrated (drop with reason)"
            if t == "UNKNOWN":
                unknown_tags.setdefault(st.get("tag", "?"), set()).add(svc)
            if t == "INVOKE":
                ref = st.get("service", "")
                tgt = _normalize_service_ref(ref)
                cfg["calls_service"] = tgt
                if tgt in leaf:
                    k = leaf[tgt]
                    cfg["boomi_target"] = ("Connector operation (adapter service: " + (nodes[tgt]["ndf"]["values"].get("adapterTypeName") or "adapter") + ")"
                                           if k == "adapter" else "XSLT: Map or XSLT Stylesheet component" if k == "xslt"
                                           else "Data Process / Groovy (port Java service algorithm)")
                    cfg["leaf_kind"] = k
                elif tgt in service_steps:
                    cfg["calls_component"] = svc_map.get(tgt, "")
                for mp_key in ("input_map", "output_map"):
                    if st.get(mp_key):
                        cfg[mp_key] = st[mp_key]
                        for se in st[mp_key].get("sets", []):
                            for g in se.get("global_variables", []):
                                global_vars.setdefault(g, set()).add(svc)
            if t == "MAP":
                cfg["map"] = st["map"]
                for cp in st["map"]["copies"]:
                    ir.mappings.append(ir_mod.Mapping(source=f"{svc}:{cp['from']}", target=cp["to"],
                                                      condition=cp["condition"] or None))
                for se in st["map"]["sets"]:
                    for g in se.get("global_variables", []):
                        global_vars.setdefault(g, set()).add(svc)
                    ir.mappings.append(ir_mod.Mapping(source=f"{svc}:(constant)", target=se["field"], default=se["value"],
                                                      functions=["variable substitution"] if se["variables"] else []))
                for tr in st["map"]["transformers"]:
                    for out in tr["outputs"] or [{"to": "(transformer output)"}]:
                        ir.mappings.append(ir_mod.Mapping(
                            source=f"{svc}:" + ",".join(c["from"] for c in tr["inputs"]) if tr["inputs"] else f"{svc}:(transformer)",
                            target=out.get("to", ""), functions=[tr["service"]]))
                if st["map"]["transformers"]:
                    bump("transformation", "green", "transformers")
            ir.steps.append(ir_mod.Step(id=sid, type=step_type, config=cfg, source_locator=f"{fx}#{i}:{st['name']}"))
            ir_mod.merge_traceability(ir, source_ref=str(fx), ir_ref=sid)
            if not st["disabled"]:
                bump(dim, tier, t.lower())
            if t == "SEQUENCE" and st.get("exit_on") == "DONE":
                bump("transactions", "amber", "try/catch sequences (exit-on DONE)")
            if t == "REPEAT":
                bump("transactions", "amber", "retry loops")
            if t == "BRANCH" and st.get("label_expressions"):
                bump("orchestration", "amber", "expression branches")
    for tag, svcs in sorted(unknown_tags.items()):
        ir.unresolved_questions.append(
            f"Flow step <{tag}> (in {', '.join(sorted(svcs)[:5])}) is a step type this parser doesn't know; its child steps "
            f"were still read. Check what it does in Designer and say how it should be built.")
    if global_vars:
        consolidation["global_variables"] = {g: sorted(s) for g, s in sorted(global_vars.items())}
        ir.unresolved_questions.append(
            f"Global variables used in MAP sets ({', '.join(sorted(global_vars)[:12])}): their values are environment "
            f"configuration — process properties with <PLACEHOLDER_*> values (set as environment extensions).")

    # ---- leaf services: Java (linked to its class source), adapters, connections, contracts
    by_class: dict[str, list[str]] = {}
    for n in by_kind.get("java", []):
        by_class.setdefault(n.rsplit(".", 1)[0], []).append(n)
    for cls, svcs in sorted(by_class.items()):
        src = java_src.get(cls)
        pkg_dir = nodes[svcs[0]]["folder"]
        while pkg_dir.name != "ns" and pkg_dir.parent != pkg_dir:
            pkg_dir = pkg_dir.parent
        pkg_dir = pkg_dir.parent
        jars = sorted({j.name for j in (pkg_dir / "code" / "jars").rglob("*.jar")}) if (pkg_dir / "code" / "jars").is_dir() else []
        if src:
            techs = sorted({tech for imp in src["imports"] for rx, tech in JAVA_TECH if re.search(rx, imp)})
            for tech in techs:
                ir.connections.append(ir_mod.ConnectorOperation(logical_name=cls, connector=f"custom-java ({tech})"))
            ir.unresolved_questions.append(
                f"Java class '{cls}' ({src['file']}) implements Java service(s) {', '.join(svcs)}"
                + (f"; it reaches {', '.join(techs)}" if techs else "")
                + (f"; package jars: {', '.join(jars[:6])}" if jars else "")
                + ". Port each algorithm (Groovy Data Process, map function or connector operation), not the webMethods pipeline API.")
            bump("transformation", "amber", "java services")
        else:
            compiled = (pkg_dir / "code" / "classes" / Path(*cls.split("."))).with_suffix(".class").exists()
            ir.unresolved_questions.append(
                f"Java service(s) {', '.join(svcs)} (class '{cls}') have no source in code/source"
                + (" (compiled class only)" if compiled else " and no compiled class") +
                " — the logic is not recognised; add the .java source.")
            bump("transformation", "red", "java services without source")
    for n in by_kind.get("adapter", []):
        v = nodes[n]["ndf"]["values"]
        ir.connections.append(ir_mod.ConnectorOperation(logical_name=n, connector=v.get("adapterTypeName") or "adapter",
                                                        operation=v.get("adapterServiceTemplate") or None,
                                                        secret_ref="<PLACEHOLDER_CREDENTIAL>"))
    for n in by_kind.get("connection", []):
        ir.unresolved_questions.append(
            f"Adapter connection '{n}' — endpoint and credentials are not migrated; the Boomi connection will use <PLACEHOLDER_*> values.")
    for n in by_kind.get("notification", []):
        ir.unresolved_questions.append(
            f"Adapter notification '{n}' (polling / listener) publishes an event: the messaging trigger that subscribes to its "
            f"document starts that integration; in Boomi it becomes a listener or a scheduled poll of the same connector.")
    if by_kind.get("adapter"):
        bump("connectivity", "green", "adapter services")
    for n in by_kind.get("document", []):
        flds = nodes[n]["ndf"]["fields"]
        ir.contracts.append(ir_mod.DataContract(name=n, format="record", schema_ref=str(nodes[n]["folder"] / "node.ndf"),
                                                cardinality=f"{len(flds)} fields"))
        consolidation.setdefault("document_types", {})[n] = flds
    for n in service_steps:
        sig = nodes[n]["ndf"].get("sig", {})
        if sig:
            consolidation.setdefault("signatures", {})[n] = {k: [f["name"] for f in v] for k, v in sig.items()}
    if by_kind.get("unknown"):
        ir.unresolved_questions.append(
            f"Node(s) of unrecognised type: {', '.join(by_kind['unknown'][:10])} — classify them (service, document, "
            f"connection, trigger) before planning; BLOCKER for any integration that calls them.")

    # ---- common framework services: the project's own error / audit handlers
    candidates = []
    for n in sorted(x for x, d in nodes.items() if d["library"] and d["kind"] in ("flow", "java")):
        last = n.rsplit(".", 1)[-1]
        role = "error" if HANDLER_NAME.search(last) else "audit" if AUDIT_NAME.search(last) else ""
        if role:
            candidates.append({"service": n, "role": role, "package": nodes[n]["package"]})
    if candidates:
        consolidation["handler_candidates"] = candidates
        for c in candidates:
            ir.unresolved_questions.append(
                f"Framework service '{c['service']}' (package {c['package']}) looks like the project's common {c['role']} handler: "
                f"/migration-plan maps calls to it onto the {c['role']} handler slot (Process Route, C03/C04) instead of "
                f"rebuilding it in every integration.")

    for dim, tier in worst.items():
        ir_mod.score_dimension(ir, dim, tier, ", ".join(sorted(why[dim])) or f"{len(service_steps)} FLOW service(s) parsed")

    if consolidation:
        for svc in [x for x in consolidation["recursive_services"] if x not in consolidation["unreachable_cycles"]]:
            ir.unresolved_questions.append(
                f"Flow '{svc}' is recursive (calls itself directly or via a cycle). It is planned as a "
                f"standalone common subprocess. BLOCKER: confirm the recursion bound/termination before building.")
        for svc in consolidation["unreachable_cycles"]:
            ir.unresolved_questions.append(
                f"Flow '{svc}' is not reachable from any integration entry point (orphan or call cycle). "
                f"BLOCKER: confirm the real entry point (re-run with --entry) or confirm it is dead code to drop.")
        for r in sorted(registrars):
            ir.unresolved_questions.append(
                f"Startup service '{r}' only registers scheduled tasks (pub.scheduler): not migrated as a process; each "
                f"scheduled service gets a Boomi process schedule instead (/deploy, ProcessSchedules API).")
        unused = [x for x in consolidation.get("unused_library", []) if x in service_steps and x not in registrars]
        if unused:
            ir.unresolved_questions.append(
                f"Library service(s) {', '.join(unused[:12])}{' ...' if len(unused) > 12 else ''} (common / utility code) "
                f"are not called by any integration in this selection — not built.")
        deps = {d for m in manifests.values() for d in m["dependencies"]}
        for ext, callers_ in consolidation["external_invokes"].items():
            hint = builtin_hint(ext)
            if hint or re.match(r"(?i)^(pub|wm)[.:]", ext):
                ir.unresolved_questions.append(
                    f"Built-in service '{ext}' (from {', '.join(callers_)}) — translate to the native Boomi equivalent: "
                    f"{hint or 'check the WmPublic documentation'}; review the translation.")
            else:
                ir.unresolved_questions.append(
                    f"INVOKE of '{ext}' (from {', '.join(callers_)}) is not in this package or any package provided "
                    f"(declared dependencies: {', '.join(sorted(deps)) or 'none'}). Add the package that contains it, or "
                    f"give the component ID of an existing Boomi process that replaces it.")
        if consolidation["recursive_services"] or consolidation["unreachable_cycles"]:
            ir_mod.score_dimension(ir, "artifacts", "amber", "recursive/unreachable flow(s) need review")
        elif "artifacts" not in ir.complexity.dimensions:
            ir_mod.score_dimension(ir, "artifacts", "green", f"{len(pkgs)} package(s); {len(consolidation['shared_subprocesses'])} common subprocess(es); "
                                   f"{len(by_kind.get('adapter', []))} adapter / {len(by_kind.get('java', []))} java service(s)")
        if len(consolidation.get("integrations", [])) == 1:
            i0 = consolidation["integrations"][0]
            ir.trigger = ir_mod.Trigger(type="listener" if i0["is_listener"] else "manual", configuration={"source": i0["trigger_source"]})
    elif service_steps == {} and pkgs:
        consolidation = ir.consolidation = {"packages": {n: {"library": n in library_pkgs} for n in present}, "notes": notes}
    if pkgs and not consolidation.get("integrations") and library_pkgs & present:
        ir.unresolved_questions.append(
            f"No integration entry point found: {', '.join(sorted(library_pkgs & present))} look like shared library "
            f"package(s). Their services are built as Common_ subprocesses only when an integration calls them. Add the "
            f"packages that use them, or name an entry with --entry.")
    ir.complexity.rollup()
    return ir


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("package_dir", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--outline", action="store_true", help="print each FLOW service as a readable step tree")
    parser.add_argument("--entry", action="append", default=None,
                        help="Override auto-detected integration entry service (repeatable)")
    args = parser.parse_args()

    try:
        ir = parse_package(args.package_dir, args.entry)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(ir.to_dict(), indent=2))
    else:
        print(f"Source: {ir.source_id}  [{ir.complexity.tier.upper()}]")
        for pn, pv in (ir.consolidation or {}).get("packages", {}).items():
            print(f"  Package {pn}" + (" (library)" if pv.get("library") else "")
                  + (f"  requires: {', '.join(pv.get('requires', {}))}" if pv.get("requires") else "")
                  + (f"  required by: {', '.join(pv.get('required_by', []))}" if pv.get("required_by") else ""))
        for nt in (ir.consolidation or {}).get("notes", []):
            print(f"  note: {nt}")
        print(f"  Steps: {len(ir.steps)}  Mappings: {len(ir.mappings)}  Connections: {len(ir.connections)}  Contracts: {len(ir.contracts)}")
        for dim, v in ir.complexity.dimensions.items():
            print(f"  {dim}: {v['tier']} — {v['reason']}")
        c = ir.consolidation
        if c and "integrations" in c:
            print(f"  Consolidation: {len(c['integrations'])} integration process(es), "
                  f"{len(c['shared_subprocesses'])} common subprocess(es)")
            for i in c["integrations"]:
                print(f"    PROCESS {i['process']} [{i.get('trigger', '')}] <- {i['source_flow_count']} source flow(s); "
                      f"calls: {', '.join(i['calls_shared']) or '-'}; uses: {', '.join(i.get('uses_leaf_services', [])) or '-'}")
            for sp in c["shared_subprocesses"]:
                print(f"    SUBPROCESS {sp['process']} used by {', '.join(sp['used_by'])}")
        if args.outline:
            for svc, lines in c.get("service_outlines", {}).items():
                print(f"\n  {svc}:")
                for ln in lines:
                    print(f"    {ln}")
        for q in ir.unresolved_questions:
            print(f"  ! {q}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
