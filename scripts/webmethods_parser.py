"""
webmethods_parser.py — parses an IBM webMethods Integration Server package into a
common_ir.IntegrationIR, per `references/migration-mapping/celigo-webmethods-iib-mapping.md`
sections 3.1-3.4.

A webMethods package (see `webmethods-source/README.md`) is a directory containing:
  manifest.v3                  — package identity, dependencies, startup/shutdown services
  ns/<namespace>/node.ndf       — element metadata (per folder/service/document type)
  ns/<namespace>/node.idf       — signature (inputs/outputs) for services
  ns/<namespace>/flow.xml       — FLOW service steps (MAP, INVOKE, BRANCH, LOOP, REPEAT,
                                  SEQUENCE, EXIT) and pipeline
  ns/<namespace>/java.frag      — marks a Java service; code lives under code/source
  code/source, code/classes, code/jars, lib/ — custom Java service implementation
  config/, resources/           — package config, global variables (sanitized)

This is a best-effort structural parser: webMethods' actual manifest/ndf/flow.xml formats
vary by version and by whether a package was exported via VCS checkout or Designer export.
Per the mapping document's "Important Implementation Note", validate against a real export
from the actual tenant/version before relying on this for production migrations — this
parser degrades gracefully (flags what it can't parse) rather than guessing.

Usage:
    python scripts/webmethods_parser.py path/to/PackageName --json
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

# flow.xml step element -> (IR step type, Boomi target pattern, dimension, tier) per mapping
# doc section 3.4. Tier here is a starting default; specific content (e.g. a Java service's
# own complexity) can push it to amber/red the same way the IIB adapter does.
FLOW_STEP_MAP = {
    "MAP": ("map", "Boomi Map / Set Properties", "transformation", "green"),
    "INVOKE": ("invoke", "Process Call or connector operation", "orchestration", "green"),
    "BRANCH": ("decision", "Decision or Route", "orchestration", "amber"),
    "LOOP": ("loop", "Document flow, Map looping, Flow Control or process loop", "orchestration", "amber"),
    "REPEAT": ("loop", "Flow Control retry loop", "transactions", "amber"),
    "SEQUENCE": ("sequence", "Try/Catch and controlled process paths", "transactions", "amber"),
    "EXIT": ("exit", "Try/Catch and controlled process paths", "transactions", "amber"),
}

# Well-known WmPublic / Wm* built-ins -> native Boomi construct (translated, not blocked).
BUILTIN_HINTS = [
    (r"^pub\.flow:debugLog$", "Notify shape (logging) — metadata only in production"),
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
    (r"^pub\.(security|scheduler|remote):", "Platform feature — redesign (see mapping doc)"),
]


def builtin_hint(service: str) -> str | None:
    for rx, hint in BUILTIN_HINTS:
        if re.search(rx, service):
            return hint
    return None


def _parse_manifest(package_dir: Path) -> dict:
    manifest_path = package_dir / "manifest.v3"
    result = {"name": package_dir.name, "dependencies": [], "startup": [], "shutdown": [], "found": False}
    if not manifest_path.exists():
        return result
    result["found"] = True
    text = manifest_path.read_text(encoding="utf-8", errors="replace")
    # manifest.v3 is a Java properties-style file; requires= lists dependencies.
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("requires="):
            result["dependencies"] = [d.strip() for d in line.split("=", 1)[1].split(",") if d.strip()]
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
            m["sets"].append({"field": _clean_path(c.get("FIELD", "")), "value": _mapset_value(c),
                              "variables": c.get("VARIABLES") == "true"})
        elif t == "MAPDELETE":
            m["deletes"].append(_clean_path(c.get("FIELD", "")))
        elif t == "MAPINVOKE":
            inner = [_parse_map(x) for x in c if isinstance(x.tag, str) and etree.QName(x).localname.upper() == "MAP"]
            m["transformers"].append({"service": c.get("SERVICE", ""),
                                      "inputs": [cp for x in inner if x["mode"] == "INPUT" for cp in x["copies"]],
                                      "outputs": [cp for x in inner if x["mode"] == "OUTPUT" for cp in x["copies"]]})
    return m


STEP_TAGS = set(FLOW_STEP_MAP) | {"MAPINVOKE"}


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
            if tag not in STEP_TAGS:
                continue
            dis = disabled or c.get("DISABLED") == "true"
            st = {"type": "INVOKE" if tag == "MAPINVOKE" else tag, "name": c.get("NAME") or c.get("SERVICE") or tag,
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
                st["count"] = c.get("COUNT", ""); st["repeat_on"] = c.get("REPEAT-ON", ""); st["back_off"] = c.get("BACK-OFF", "")
            elif tag == "SEQUENCE":
                st["exit_on"] = c.get("EXIT-ON", "FAILURE")
            elif tag == "EXIT":
                st["exit_from"] = c.get("FROM", ""); st["signal"] = c.get("SIGNAL", ""); st["message"] = c.get("FAILURE-MESSAGE", "")
            steps.append(st)
            if tag in ("BRANCH", "LOOP", "REPEAT", "SEQUENCE"):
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
    if "trigger" in blob:
        return "trigger"
    if "adapter" in blob or "adapterTypeName" in ndf["values"] or any(k.lower().startswith("adapter") for k in ndf["values"]):
        return "connection" if "connection" in blob else "adapter"
    if "webservice" in blob or "wsd" in blob or "ws_desc" in blob:
        return "wsd"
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
    depth = {s: 1 for s in services}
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
                        extra_entries: list[str] | None = None) -> dict:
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
        extra = {_normalize_service_ref(x) for x in (extra_entries or [])}
        entries = sorted(n for n in names if (n in services and not callers[n]) or n in startup_norm or n in extra)
    # A cycle with no outside caller has no root -- surface it rather than drop it.
    covered = set(entries)
    for e in entries:
        covered |= reach_cache[e]
    orphan_cycles = sorted(n for n in names if n not in covered)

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
        "leaf_services": {n: {"kind": k, "used_by": sorted(bname(e) for e in entries if n in reach_cache[e])}
                          for n, k in sorted(leaf.items())},
    }


def parse_package(package_dir: Path, entry_points: list[str] | None = None) -> ir_mod.IntegrationIR:
    if not package_dir.exists():
        raise FileNotFoundError(f"Package directory not found: {package_dir}")

    manifest = _parse_manifest(package_dir)
    ir = ir_mod.IntegrationIR(source_platform="webmethods", source_id=package_dir.name, business_name=package_dir.name)
    if not manifest["found"]:
        ir.unresolved_questions.append(
            "manifest.v3 not found — package dependency/startup/shutdown info unavailable; "
            "confirm this is a complete package export, not a partial file selection.")
        ir_mod.score_dimension(ir, "artifacts", "red", "manifest.v3 missing")

    ns = package_dir / "ns"
    if not ns.is_dir():
        ir.unresolved_questions.append("No ns/ folder — nothing to migrate, or this isn't a webMethods package directory "
                                       "(expected ns/<namespace>/<service>/node.ndf layout).")
        ir_mod.score_dimension(ir, "artifacts", "red", "no ns/ folder")
        ir.complexity.rollup()
        return ir

    # ---- inventory every node: flow / java / adapter / document / trigger / wsd / connection
    nodes: dict[str, dict] = {}
    for folder in sorted({p.parent for p in ns.rglob("node.ndf")} | {p.parent for p in ns.rglob("flow.xml")}):
        name = _service_name_from_ns_path(folder / "node.ndf", package_dir)
        ndf = _parse_ndf(folder / "node.ndf") if (folder / "node.ndf").exists() else {"values": {}, "fields": [], "sig": {}, "refs": []}
        kind = classify_node(ndf, folder)
        nodes[name] = {"kind": kind, "ndf": ndf, "folder": folder}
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
    leaf = {n: d["kind"] for n, d in nodes.items() if d["kind"] in ("java", "adapter")}

    # Triggers and web-service providers start integrations: their referenced services are entries.
    trigger_targets: dict[str, str] = {}
    for t in by_kind.get("trigger", []) + by_kind.get("wsd", []):
        for ref in nodes[t]["ndf"]["refs"]:
            tgt = _normalize_service_ref(ref)
            if tgt in service_steps or tgt in leaf:
                trigger_targets[tgt] = f"{nodes[t]['kind']}:{t}"
    consolidation = build_consolidation(service_steps, manifest["startup"], entry_points,
                                        leaf_services=leaf, extra_entries=list(trigger_targets)) if service_steps else {}
    ir.consolidation = consolidation
    svc_map = consolidation.get("service_to_component", {})
    for integ in consolidation.get("integrations", []):
        e = integ["entry_service"]
        integ["trigger"] = ("listener" if e in trigger_targets else "schedule/startup" if integ["kind"] == "startup"
                            else "unknown — called externally, scheduled or exposed; confirm")
        integ["trigger_source"] = trigger_targets.get(e, "")
        integ["is_listener"] = e in trigger_targets
        if e not in trigger_targets and integ["kind"] != "startup":
            ir.unresolved_questions.append(
                f"[{e}] Trigger not specified in the package — no trigger/web-service descriptor references this entry "
                f"service and it isn't a startup service. State how it is started (scheduler task, REST/SOAP exposure, "
                f"messaging trigger, called by another package).")
    consolidation["service_outlines"] = {n: outline(st) for n, st in service_steps.items()}
    consolidation["node_inventory"] = {k: sorted(v) for k, v in sorted(by_kind.items())}

    worst = {"orchestration": "green", "transactions": "green", "transformation": "green", "connectivity": "green"}
    why: dict[str, set] = {k: set() for k in worst}

    def bump(dim, tier, reason):
        if ir_mod.TIER_RANK[tier] > ir_mod.TIER_RANK[worst[dim]]:
            worst[dim] = tier; why[dim] = set()
        if tier == worst[dim] and tier != "green":
            why[dim].add(reason)

    for svc, steps in service_steps.items():
        fx = nodes[svc]["folder"] / "flow.xml"
        for i, st in enumerate(steps):
            t = st["type"]
            step_type, target, dim, tier = FLOW_STEP_MAP.get(t, FLOW_STEP_MAP["INVOKE"])
            cfg = {"webmethods_step": t, "boomi_target": st.get("builtin") or target, "source_service": svc,
                   "boomi_component": svc_map.get(svc, ""), "depth": st["depth"], "parent": st["parent"],
                   "label": st["label"], "comment": st["comment"], "disabled": st["disabled"]}
            for k in ("switch", "in_array", "out_array", "count", "repeat_on", "back_off", "exit_on", "exit_from", "signal", "message"):
                if st.get(k):
                    cfg[k] = st[k]
            sid = f"{svc}#{i}:{t}"
            if st["disabled"]:
                cfg["boomi_target"] = "Disabled in source — not migrated (drop with reason)"
            if t == "INVOKE":
                ref = st.get("service", "")
                tgt = _normalize_service_ref(ref)
                cfg["calls_service"] = tgt
                if tgt in leaf:
                    k = leaf[tgt]
                    cfg["boomi_target"] = ("Connector operation (adapter service: " + (nodes[tgt]["ndf"]["values"].get("adapterTypeName") or "adapter") + ")"
                                           if k == "adapter" else "Data Process / Groovy (port Java service algorithm)")
                    cfg["leaf_kind"] = k
                elif tgt in service_steps:
                    cfg["calls_component"] = svc_map.get(tgt, "")
                for mp_key in ("input_map", "output_map"):
                    if st.get(mp_key):
                        cfg[mp_key] = st[mp_key]
            if t == "MAP":
                cfg["map"] = st["map"]
                for cp in st["map"]["copies"]:
                    ir.mappings.append(ir_mod.Mapping(source=f"{svc}:{cp['from']}", target=cp["to"],
                                                      condition=cp["condition"] or None))
                for se in st["map"]["sets"]:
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

    # ---- leaf services, connections, contracts
    for n in by_kind.get("java", []):
        ir.unresolved_questions.append(
            f"Java service '{n}' requires manual algorithm review — port the core algorithm (Groovy Data Process "
            f"or map function), not the webMethods pipeline API.")
        bump("transformation", "amber", "java services")
    for n in by_kind.get("adapter", []):
        v = nodes[n]["ndf"]["values"]
        ir.connections.append(ir_mod.ConnectorOperation(logical_name=n, connector=v.get("adapterTypeName") or "adapter",
                                                        operation=v.get("adapterServiceTemplate") or None,
                                                        secret_ref="<PLACEHOLDER_CREDENTIAL>"))
    for n in by_kind.get("connection", []):
        ir.unresolved_questions.append(
            f"Adapter connection '{n}' — endpoint and credentials are not migrated; the Boomi connection will use <PLACEHOLDER_*> values.")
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
        for ext, callers_ in consolidation["external_invokes"].items():
            hint = builtin_hint(ext)
            if hint or re.match(r"(?i)^(pub|wm)[.:]", ext):
                ir.unresolved_questions.append(
                    f"Built-in service '{ext}' (from {', '.join(callers_)}) — translate to the native Boomi equivalent: "
                    f"{hint or 'check the WmPublic documentation'}; review the translation.")
            else:
                ir.unresolved_questions.append(
                    f"INVOKE of '{ext}' (from {', '.join(callers_)}) is not in this package. BLOCKER: add the "
                    f"package that contains it (manifest requires: {', '.join(manifest['dependencies']) or 'none'}), "
                    f"or give the component ID of an existing Boomi process that replaces it.")
        if consolidation["recursive_services"] or consolidation["unreachable_cycles"]:
            ir_mod.score_dimension(ir, "artifacts", "amber", "recursive/unreachable flow(s) need review")
        elif "artifacts" not in ir.complexity.dimensions:
            ir_mod.score_dimension(ir, "artifacts", "green", f"{len(consolidation['shared_subprocesses'])} common subprocess(es); "
                                   f"{len(by_kind.get('adapter', []))} adapter / {len(by_kind.get('java', []))} java service(s)")
        if len(consolidation.get("integrations", [])) == 1:
            i0 = consolidation["integrations"][0]
            ir.trigger = ir_mod.Trigger(type="listener" if i0["is_listener"] else "manual", configuration={"source": i0["trigger_source"]})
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
        print(f"Package: {ir.source_id}  [{ir.complexity.tier.upper()}]")
        print(f"  Steps: {len(ir.steps)}  Mappings: {len(ir.mappings)}  Connections: {len(ir.connections)}  Contracts: {len(ir.contracts)}")
        for dim, v in ir.complexity.dimensions.items():
            print(f"  {dim}: {v['tier']} — {v['reason']}")
        c = ir.consolidation
        if c:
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
