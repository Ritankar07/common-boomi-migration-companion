"""
tibco_parser.py — parses a TIBCO BusinessWorks project (BW 5.x and BW 6.x / CE) into a
common_ir.IntegrationIR, the same shape the IIB, webMethods and Celigo parsers produce.

Supported source layouts (see `tibco-source/README.md`):
  BW 5.x   Designer project (multi-file format; the folder holding vcrepo.dat):
             **/*.process            pd:ProcessDefinition: starter / activity / group / transition,
                                     pd:startType / pd:endType (process input / output schema)
             groups                  pd:groupType = inputLoop | repeat | while | errorLoop |
                                     criticalSection | simpleGroup | transaction groups
             **/*.serviceagent       SOAP Service Agent: operation -> implementing process
             defaultVars/**/defaultVars.substvar   global variables (folder = name prefix)
             Shared resources        *.sharedjdbc *.sharedhttp *.sharedjmscon *.sharedjmsapp
                                     *.sharedftp *.sharedparse *.sharedvariable
                                     *.jobsharedvariable *.id *.httpProxy *.rvtransport ...
             *.xsd *.wsdl *.dtd *.aeschema
  BW 6.x / CE  application module (+ the .application project, + shared modules):
             **/*.bwp                BPEL process: scope / flow + links (transitions with
                                     tibex:linkType SUCCESS | SUCCESSWITHCONDITION |
                                     SUCCESSWITHNOCONDITION | ERROR), pick / receive (service
                                     entry), tibex:receiveEvent (process starters: timer, JMS,
                                     file poller, HTTP receiver ...), tibex:activityExtension
                                     (palette activities: bwext:BWActivity/@activityTypeID and
                                     their configuration attributes), invoke (Call Process via
                                     tibex:ReferenceWire, or a REST / SOAP reference binding),
                                     forEach / while / repeatUntil / if, faultHandlers
             META-INF/module.bwm     components (which processes are entry points) and service
                                     bindings (REST path + HTTP methods, SOAP), module properties
             META-INF/*.substvar     module / application properties
             Resources/**/*Resource  shared resources (jdbcResource, jmsConnResource,
                                     httpConnResource, httpClientResource, ...)
             Schemas/*.xsd, Service Descriptors/*.wsdl|*.json|*.yaml
  Archives  *.ear / *.jar / *.par / *.zip are unpacked into .migration-staging when the folder
            holds no process files (a deployment archive instead of the project).

Like webmethods_parser, this is a best-effort structural parser. Real BW exports vary by
version and plugin set: anything it cannot classify is flagged (unresolved_questions /
artifacts dimension) rather than guessed. Values are never read from shared resources or
substitution variables: only their names, the global variables / module properties they use
and, for databases, the vendor implied by the driver class.

Integration structure: every process that has a starter (event source / timer / service
entry / module.bwm component) or that nothing else calls is an integration entry point.
Processes called via Call Process are analysed with the same call-graph logic as webMethods
(webmethods_parser.build_consolidation): single-use callees fold into one MAIN_ process;
processes shared by 2+ integrations become Common_ subprocesses.

Usage:
    python scripts/tibco_parser.py path/to/Project [--json] [--outline] [--entry orders.CreateOrder]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
import zipfile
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
    "command": ("invoke", "OS command: no direct equivalent — redesign as a connector or script", "transformation", "amber"),
    "shared_var": ("map", "Dynamic Process Property (job variable) or persisted Process Property / Document Cache (shared variable)", "orchestration", "amber"),
    "sleep": ("invoke", "Flow Control / process schedule design", "orchestration", "amber"),
    "adapter": ("invoke", "ActiveEnterprise adapter: matching Boomi connector (SAP, Siebel, ...) — confirm via /marketplace", "connectivity", "amber"),
    "unknown": ("invoke", "Unrecognised activity — BLOCKER until its behaviour is known", "artifacts", "amber"),
}
# Shown in the outline only; never become IR steps (no Boomi shape of their own).
NOOP = "noop"

# Ordered (regex on the lower-cased activity type / BW6 activityTypeID, category). First match wins.
CLASSIFIERS = [
    (r"\bnullactivity|\.null$|\.empty$|internal\.(start|end)|\.label$", NOOP),
    (r"checkpoint", "checkpoint"),
    (r"callprocess|call.?process|subprocess|callsubprocess", "call_process"),
    (r"sharedvariable|jobvariable|getcontext|setcontext|\.assign(activity)?$|pe\.core\.assign", "shared_var"),
    (r"httpresponse|sendhttpresponse|sendreply|sendfault|replyactivity|\.reply$|jmsreply|replytojms|soapsendreply|respond", "reply"),
    (r"catch|rethrow|generateerror|generate.?error|throw|\.error", "error"),
    (r"critical|waitnotify|wait.?for|notify|lock|rollback|commit|transaction", "txn"),
    (r"parsexml|renderxml|xmlparse|xmlrender|parsejson|renderjson|jsonparse|jsonrender|parsedata|renderdata|parse|render", "parse_render"),
    (r"mapper|xslt|transform|mapping", "mapper"),
    (r"externalcommand|execute.?command|enginecommand", "command"),
    (r"java", "java"),
    (r"jdbc|sql|database|\.db\b", "db"),
    (r"jms|ems|rvsend|rvreceive|\.rv\.|kafka|\bmq|tibrv|ftl|confirm", "messaging"),
    (r"http|soap|rest|wsdl|invoke|webservice|\.ws", "http_soap"),
    (r"file|ftp|sftp|disk", "file"),
    (r"mail|smtp|pop3|imap", "mail"),
    (r"inspector|writetolog|\blog\b|\.log$|logactivity", "log"),
    (r"sleep|timer\.sleep", "sleep"),
    (r"plugin\.ae\.|aepublisher|aesubscriber|aerpc|adapter", "adapter"),
]
STARTER_HINTS = re.compile(r"receiver|receive|listener|eventsource|subscriber|poller|timer|onstartup|scheduler|starter|onmessage|signalin")
LISTENER_HINTS = re.compile(r"http|soap|rest|jms|ems|\.rv|tcp|mail|webservice|kafka|\bmq|ftl|signalin|subscriber")
SCHEDULE_HINTS = re.compile(r"timer|schedul|onstartup|cron")
FILE_HINTS = re.compile(r"file|ftp|sftp|disk|poller")
SECRET_KEY = re.compile(r"(?i)pass(word)?|secret|token|apikey|privatekey|credential|user(name)?$|login")
SUMMARY_KEYS = re.compile(
    r"(?i)^(statement|sqlStatement|sql|destination|destinationName|destinationQueue|destinationTopic|queue|topic|subject|"
    r"url|uri|path|basePath|resourcePath|relativePath|method|httpMethod|fileName|filename|directory|pollInterval|"
    r"pollingInterval|operation|operationName|soapAction|serviceName|portName|tableName|procedureName|timeout|maxRows|"
    r"commit|batchUpdate|timeInterval|TimeInterval|intervalUnit|FrequencyIndex|Frequency|runOnce|startTime|StartTime|"
    r"className|methodName|messageType|deliveryMode|acknowledgeMode|spawn|processName|role)$")
# BW5 shared-resource references inside activity config text (project-relative paths).
BW5_RESOURCE_RE = re.compile(r"\.(shared\w+|jobsharedvariable|httpProxy|rvtransport|id|adr3|aeschema|serviceagent|"
                             r"\w*[Cc]onnection|\w*[Rr]esource|jdbc\w*)$")
# BW6 activity attributes that name a shared resource (dotted name, no extension).
BW6_RESOURCE_ATTR = re.compile(r"(?i)(sharedresource|resource|connectionreference|connection|connector|httpclient|"
                               r"variableresource|sharedvariable|jdbcsharedresource|keystore|sslclient|identity)$")
RESOURCE_KIND = [  # (regex on file extension / type, kind)
    (r"jdbc", "database"), (r"jmsapp", "jms-properties"), (r"jms|ems", "jms"), (r"httpclient", "http-client"),
    (r"httpconn|sharedhttp|httpconnector", "http-listener"), (r"httpproxy|proxy", "http-proxy"),
    (r"sftp", "sftp"), (r"ftp", "ftp"), (r"smtp|mail", "mail"), (r"jobsharedvariable", "state"),
    (r"sharedvariable", "state"), (r"sharedparse|dataformat", "data-format"),
    (r"ssl|keystore|trust|\.id$|^id$|idresource|identity", "security"), (r"jndi", "jndi"), (r"rv|ftl", "messaging"),
    (r"tcp", "tcp"), (r"ldap", "ldap"), (r"javaglobal|javaschema", "java"), (r"adr3|aeschema|adapter", "adapter"),
]
DB_VENDORS = [("oracle", "Oracle"), ("sqlserver", "SQL Server"), ("mssql", "SQL Server"), ("db2", "DB2"),
              ("mysql", "MySQL"), ("mariadb", "MariaDB"), ("postgres", "PostgreSQL"), ("sybase", "Sybase"),
              ("teradata", "Teradata"), ("hana", "SAP HANA")]
# Packages a Java activity's class imports -> the system it reaches (for the plan and feasibility).
JAVA_TECH = [(r"^io\.nats\.", "NATS"), (r"^com\.ibm\.mq", "IBM MQ"), (r"^org\.apache\.kafka", "Kafka"),
             (r"^(javax|jakarta)\.jms", "JMS"), (r"^(java|javax)\.sql", "Database (JDBC)"),
             (r"^(javax|jakarta)\.mail", "Mail"), (r"^(org\.apache\.http|java\.net\.http|okhttp3)|HttpURLConnection$", "HTTP"),
             (r"^(com\.amazonaws|software\.amazon)", "AWS"), (r"^(com\.azure|com\.microsoft\.azure)", "Azure"),
             (r"^(com\.jcraft\.jsch|org\.apache\.commons\.net\.ftp|org\.apache\.sshd)", "SFTP / FTP"),
             (r"^redis\.clients|^io\.lettuce", "Redis"), (r"^com\.mongodb|^org\.mongodb", "MongoDB"),
             (r"^com\.rabbitmq", "RabbitMQ"), (r"^org\.eclipse\.paho", "MQTT"), (r"^org\.elasticsearch", "Elasticsearch")]
# TIBCO engine properties (BW.APPNODE.NAME, BW.HOST.NAME, ...): runtime-provided, not configuration.
ENGINE_VAR = re.compile(r"^BW\.[A-Z0-9_.]+$")
BPEL_ACT = {"receive", "pick", "reply", "invoke", "assign", "if", "while", "repeatuntil", "foreach", "throw",
            "rethrow", "wait", "empty", "exit", "compensate", "compensatescope", "validate", "scope", "flow", "sequence"}
NO_PLAIN_ACT = {"scope", "flow", "sequence"}
BW5_GROUP = {"inputloop": "loop", "repeat": "loop", "while": "loop", "errorloop": "loop", "iterate": "loop",
             "criticalsection": "txn", "simplegroup": NOOP, "transactiongroup": "txn", "transaction": "txn"}


def _local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _attr(el, name: str) -> str:
    for k, v in el.attrib.items():
        if etree.QName(k).localname.lower() == name.lower():
            return v
    return ""


def _child(el, name: str):
    return next((c for c in el if _local(c).lower() == name.lower()), None)


def _child_text(el, name: str) -> str:
    c = _child(el, name)
    return (c.text or "").strip() if c is not None and c.text else ""


def _dotted(ref: str) -> str:
    ref = ref.strip().replace("\\", "/").lstrip("/")
    ref = re.sub(r"\.(process|bwp|bwsp)$", "", ref, flags=re.I)
    return ref.replace("/", ".").replace(":", ".")


def _resolve_ref(ref: str, names: set[str], aliases: dict[str, str]) -> str:
    """Call refs are project-relative ('/Processes/Orders/Create.process') or BW6 process names
    ('orders.Create'); canonical names are folder-relative. Match alias, exact, then suffix."""
    d = _dotted(ref)
    if d in aliases:
        return aliases[d]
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


def _starter_cat(type_str: str) -> str:
    t = (type_str or "").lower()
    if SCHEDULE_HINTS.search(t):
        return "starter_schedule"
    if FILE_HINTS.search(t) and not LISTENER_HINTS.search(t):
        return "starter_file"
    return "starter_listener"


# --------------------------------------------------------------------------- bindings / config

XSL = "http://www.w3.org/1999/XSL/Transform"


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
    """The activity's OWN input bindings (direct inputBindings child only, so containers never
    collect their children's mappings): [{target, source(XPath), kind, loop, condition}]"""
    out: list[dict] = []
    for ib in el:
        if _local(ib).lower() != "inputbindings":
            continue
        has_expr = False
        for b in ib.iter():
            if _local(b).lower() == "inputbinding" and b.get("expression"):
                has_expr = True
                try:  # BW6 stores the XSLT as an escaped string
                    _walk_bindings(etree.fromstring(b.get("expression").encode("utf-8")), [], "", "", out)
                except etree.XMLSyntaxError:
                    out.append({"target": "(unparsed binding)", "source": b.get("expression")[:120], "kind": "raw", "loop": "", "condition": ""})
        if not has_expr:
            _walk_bindings(ib, [], "", "", out)
    for o in out:
        o["target"] = "/".join(x for x in o["target"].split("/") if x not in ("stylesheet", "template", ""))
    return out


def _bw6_config(el) -> tuple[str, dict, list[str], str]:
    """(activityTypeID, summary, resource refs, process ref) from an activity's own
    bwext:BWActivity (under tibex:config or tibex:eventSource)."""
    bwa = None
    for c in el:
        if _local(c).lower() in ("config", "eventsource"):
            bwa = next((d for d in c.iter() if _local(d) == "BWActivity"), None)
            if bwa is not None:
                break
    if bwa is None:
        return "", {}, [], ""
    typ = _attr(bwa, "activityTypeID")
    summary, resources, pref = {}, [], ""
    for d in bwa.iter():
        if not isinstance(d.tag, str):
            continue
        for k, v in d.attrib.items():
            ln = etree.QName(k).localname
            if not v or ln in ("type", "href", "id", "version", "activityTypeID"):
                continue
            if ln.lower() in ("processname", "subprocessname") and not pref:
                pref = v
            if BW6_RESOURCE_ATTR.search(ln) and not SECRET_KEY.search(ln) and v not in resources:
                resources.append(v)
            if SUMMARY_KEYS.match(ln) and not SECRET_KEY.search(ln):
                summary[ln] = " ".join(v.split())[:200]
    return typ, summary, resources, pref


def _bw5_config(el) -> tuple[dict, list[str], str, bool]:
    """(summary, resource refs, process ref, spawn) from a BW5 activity's own <config>."""
    cfg = _child(el, "config")
    summary, resources, pref, spawn = {}, [], "", False
    for d in (cfg.iter() if cfg is not None else []):
        if not isinstance(d.tag, str):
            continue
        ln, txt = _local(d), " ".join((d.text or "").split())
        if not txt:
            continue
        if ln.lower() in ("processname", "subprocessname", "subprocess") and not pref:
            pref = txt
        if ln.lower() == "spawn" and txt.lower() == "true":
            spawn = True
        if BW5_RESOURCE_RE.search(txt) and txt not in resources:
            resources.append(txt)
        if SUMMARY_KEYS.match(ln) and not SECRET_KEY.search(ln):
            summary[ln] = txt[:200]
    return summary, resources, pref, spawn


def _act(name, typ, cat, starter=False, summary=None, resources=None, pref="", bindings=None, depth=0, **kw) -> dict:
    a = {"name": name, "type": typ, "cat": cat, "starter": starter, "summary": summary or {},
         "cfg": {"process_ref": pref, "resources": resources or []}, "bindings": bindings or [], "depth": depth}
    a.update(kw)
    return a


# --------------------------------------------------------------------------- BW 5

def _bw5_scope(container, depth: int, acts: list[dict], lines: list[str], start_name: str):
    """One process level (the process or a group): its starter / activities / groups and the
    transitions between them. Appends IR activities and outline lines (transition order)."""
    nodes: dict[str, dict] = {}
    order: list[str] = []
    for el in container:
        ln = _local(el)
        if ln not in ("starter", "activity", "group"):
            continue
        typ, name = _child_text(el, "type"), el.get("name") or _child_text(el, "name") or ln
        summary, resources, pref, spawn = _bw5_config(el)
        if ln == "group":
            cfg = _child(el, "config")
            gt = (_child_text(cfg, "groupType") if cfg is not None else "") or typ
            gl = gt.lower()
            cat = next((v for k, v in BW5_GROUP.items() if k in gl), None)
            if cat is None:
                cat = "loop" if re.search(r"loop|repeat|while|iterate", typ, re.I) else "txn"
            if re.search(r"xa|checkpoint", typ + gt, re.I):
                cat = "checkpoint"
            a = _act(name, f"{typ} ({gt})" if gt != typ else typ, cat, summary=summary, resources=resources, depth=depth, group=el)
        elif ln == "starter":
            a = _act(name, typ, _starter_cat(typ), True, summary, resources, depth=depth, bindings=_bindings(el))
        else:
            cat = _classify(typ)
            a = _act(name, typ, cat, summary=summary, resources=resources, pref=pref, bindings=_bindings(el),
                     depth=depth, spawn=spawn)
        nodes[name] = a
        order.append(name)

    trans: dict[str, list[dict]] = {}
    incoming: set[str] = set()
    for el in container:
        if _local(el) != "transition":
            continue
        ct = _child_text(el, "conditionType").lower()
        t = {"from": _child_text(el, "from"), "to": _child_text(el, "to"), "cond": ct,
             "label": _child_text(el, "xpath") if ct == "xpath" else (ct if ct not in ("", "always") else "")}
        trans.setdefault(t["from"], []).append(t)
        incoming.add(t["to"])

    seen: set[str] = set()

    def emit(a: dict, d: int, via: str):
        label = f"[{via}] " if via else ""
        extra = "; ".join(f"{k}={v}" for k, v in a["summary"].items())
        nb = len(a["bindings"])
        lines.append("  " * d + f"- {label}{a['cat'].upper()} \"{a['name']}\" ({a['type'].split('.')[-1]})"
                     + (f" {extra}" if extra else "") + (f"  [{nb} field bindings]" if nb else ""))

    def walk(nm: str, d: int, via: str):
        if nm.lower() in ("end",) and nm not in nodes:
            lines.append("  " * d + f"- {'[' + via + '] ' if via else ''}END")
            return
        a = nodes.get(nm)
        if a is None:  # the process / group start pseudo-node
            for t in trans.get(nm, []):
                walk(t["to"], d, t["label"])
            return
        if nm in seen:
            lines.append("  " * d + f"- {'[' + via + '] ' if via else ''}↺ {nm}")
            return
        seen.add(nm)
        emit(a, d, via)
        acts.append(a)
        if "group" in a:
            lines.append("  " * (d + 1) + "- (group body)")
            _bw5_scope(a.pop("group"), d + 2, acts, lines, "start")
        for t in trans.get(nm, []):
            walk(t["to"], d + 1, t["label"])

    walk(start_name, depth, "")
    if start_name not in nodes and start_name not in trans:  # BW5 'Start' pseudo node without transitions
        for nm in order:
            if nm not in incoming and nm not in seen and not nodes[nm]["starter"]:
                walk(nm, depth, "")
                break
    # Roots never reached from the start: catch activities (error paths) and orphans.
    for nm in order:
        if nm in seen:
            continue
        a = nodes[nm]
        if nm not in incoming:
            lines.append("  " * depth + ("- (catch path)" if a["cat"] == "error" else "- (not connected to the start)"))
            walk(nm, depth + 1, "")
    for nm in order:  # anything still unseen (only reachable from an unreached node)
        if nm not in seen:
            walk(nm, depth, "unreached")

    # Transition-derived steps
    for frm, ts in trans.items():
        if frm not in nodes:
            continue
        if any(t["cond"] == "error" for t in ts):
            acts.append(_act(f"{frm} (error transition)", "error-transition", "error", depth=depth))
        if any(t["cond"] not in ("", "always", "error") for t in ts):
            acts.append(_act(f"{frm} (conditional transitions)", "xpath-transition", "choice", depth=depth))


def _parse_bw5(root) -> tuple[list[dict], list[str], dict]:
    acts: list[dict] = []
    lines: list[str] = []
    st = _child(root, "starter")
    start = _child_text(root, "startName") or (st.get("name") if st is not None else "") or "Start"
    _bw5_scope(root, 0, acts, lines, start)
    meta = {"pd_name": _child_text(root, "name"),
            "input": _child(root, "startType") is not None, "output": _child(root, "endType") is not None}
    return acts, lines, meta


# --------------------------------------------------------------------------- BW 6

def _partner_links(root) -> dict[str, dict]:
    out = {}
    for pl in root.iter():
        if _local(pl) != "partnerLink" or not pl.get("name"):
            continue
        info: dict = {"kind": "own" if pl.get("myRole") and not pl.get("partnerRole") else "reference"}
        for d in pl.iter():
            if not isinstance(d.tag, str):
                continue
            pn = _attr(d, "processName")
            if pn:
                info.update(kind="process", process=pn)
                break
            xt = _attr(d, "type").lower()
            if "referencebinding" in xt or "binding" == _local(d).lower() and ("rest" in xt or "soap" in xt):
                info.update(kind="rest" if "rest" in xt else "soap" if "soap" in xt else "binding",
                            path=_attr(d, "path"), basePath=_attr(d, "basePath"), connector=_attr(d, "connector"),
                            methods=[_attr(o, "httpMethod") for o in d.iter() if isinstance(o.tag, str) and _attr(o, "httpMethod")])
        out[pl.get("name")] = info
    return out


def _link_types(flow) -> dict[str, str]:
    lk = _child(flow, "links")
    return {l.get("name"): (_attr(l, "linkType") or "SUCCESS").upper() for l in (lk if lk is not None else []) if _local(l) == "link"}


def _links_of(el) -> tuple[list[str], list[tuple[str, str]]]:
    tg = _child(el, "targets")
    sc = _child(el, "sources")
    targets = [t.get("linkName") for t in (tg if tg is not None else []) if _local(t) == "target"]
    sources = []
    for s in (sc if sc is not None else []):
        if _local(s) == "source":
            tc = _child(s, "transitionCondition")
            sources.append((s.get("linkName"), " ".join((tc.text or "").split()) if tc is not None else ""))
    return targets, sources


def _unwrap(el):
    """extensionActivity is only a wrapper around activityExtension / receiveEvent / extActivity."""
    if _local(el) == "extensionActivity":
        return next((c for c in el if isinstance(c.tag, str) and _local(c) not in ("targets", "sources")), el)
    return el


class _BW6:
    def __init__(self, root, plinks: dict, callable_: bool, services: dict):
        self.root, self.pl, self.callable, self.services = root, plinks, callable_, services
        self.acts: list[dict] = []
        self.lines: list[str] = []

    def activity(self, el, depth: int) -> dict | None:
        """IR activity for a BW6 activity element (None for pure containers)."""
        ln = _local(el)
        name = el.get("name") or ln
        if ln in ("activityExtension", "extActivity", "receiveEvent"):
            typ, summary, res, pref = _bw6_config(el)
            typ = typ or _attr(el, "type") or name
            tl = typ.lower()
            if ln == "receiveEvent" and el.get("createInstance", "").lower() == "yes":
                if re.search(r"internal\.start|\.start$", tl) or (self.callable and not STARTER_HINTS.search(tl)):
                    cat, starter = NOOP, False
                else:
                    cat, starter = _starter_cat(tl), True
            else:
                cat, starter = _classify(typ), False
                if cat in ("unknown",) and STARTER_HINTS.search(tl) and ln == "receiveEvent":
                    cat, starter = _starter_cat(tl), True
            return _act(name, typ, cat, starter, summary, res, pref, _bindings(el), depth)
        if ln in ("receive", "pick"):
            if el.get("createInstance", "").lower() != "yes":
                return _act(name, f"bpel:{ln}", "txn", depth=depth)  # mid-process wait for a message
            if self.callable:
                return _act(name, f"bpel:{ln}", NOOP, depth=depth)    # subprocess start
            entries = [el] if ln == "receive" else [m for m in el if _local(m) == "onMessage"]
            ops = [self.entry_op(m) for m in entries]
            kinds = sorted({o["kind"] for o in ops if o["kind"]})
            summary = {"operations": "; ".join(o["label"] for o in ops)} if ops else {}
            if kinds:
                summary["binding"] = ",".join(kinds)
            label = name if name not in ("pick", "receive") else (summary.get("operations") or name)
            return _act(label, f"bpel:{ln} ({','.join(kinds) or 'service'})", "starter_listener", True, summary, depth=depth,
                        service={"kind": kinds[0] if kinds else "", "operations": ops})
        if ln == "invoke":
            info = self.pl.get(el.get("partnerLink", ""), {})
            if info.get("kind") == "process":
                return _act(name, "bpel:invoke (Call Process)", "call_process", pref=info["process"], depth=depth,
                            bindings=_bindings(el))
            summary = {k: v for k, v in (("operation", el.get("operation", "")), ("path", info.get("path", "")),
                                         ("basePath", info.get("basePath", "")),
                                         ("httpMethod", ",".join(info.get("methods", [])))) if v}
            res = [info["connector"]] if info.get("connector") else []
            return _act(name, f"bpel:invoke ({info.get('kind', 'service')})", "http_soap", summary=summary, resources=res,
                        depth=depth, bindings=_bindings(el))
        simple = {"reply": "reply", "assign": "mapper", "throw": "error", "rethrow": "error", "wait": "sleep",
                  "empty": NOOP, "exit": NOOP, "validate": NOOP, "compensate": "txn", "compensatescope": "txn",
                  "if": "choice", "while": "loop", "repeatuntil": "loop", "foreach": "loop"}
        if ln.lower() in simple:
            cat = simple[ln.lower()]
            summary = {}
            if ln == "reply" and el.get("faultName"):
                summary["fault"] = el.get("faultName")
            if ln == "forEach" and el.get("parallel", "no") == "yes":
                summary["parallel"] = "yes"
            return _act(name, f"bpel:{ln}", cat, summary=summary, depth=depth, bindings=_bindings(el))
        return None

    def entry_op(self, m) -> dict:
        """One service operation a pick/onMessage (or receive) starts on: method + path from module.bwm."""
        pl, op = m.get("partnerLink", ""), m.get("operation", "")
        svc = self.services.get(pl) or {}
        bop = next((o for o in svc.get("operations", []) if o["operation"] == op), {})
        method = bop.get("method") or (svc.get("methods") or [""])[0] if svc.get("kind") == "rest" else ""
        path = svc.get("path", "")
        label = f"{method} {path}".strip() if method or path else f"{pl}.{op}"
        return {"partner_link": pl, "operation": op, "method": method, "path": path, "kind": svc.get("kind", ""),
                "service": svc.get("service", pl), "params": bop.get("params", []), "statuses": bop.get("statuses", []),
                "connector": svc.get("connector", ""), "descriptor": svc.get("descriptor", ""), "label": label}

    def line(self, a: dict, depth: int, via: str):
        extra = "; ".join(f"{k}={v}" for k, v in a["summary"].items())
        nb = len(a["bindings"])
        self.lines.append("  " * depth + f"- {'[' + via + '] ' if via else ''}{a['cat'].upper()} \"{a['name']}\" "
                          f"({a['type'].split('.')[-1] if not a['type'].startswith('bpel:') else a['type']})"
                          + (f" {extra}" if extra else "") + (f"  [{nb} field bindings]" if nb else ""))

    def node(self, raw, depth: int, via: str = ""):
        el = _unwrap(raw)
        ln = _local(el)
        if ln == "scope":
            for c in el:
                if _local(c) in ("flow", "sequence", "scope") or _local(c) in BPEL_ACT or _local(c) == "extensionActivity":
                    self.node(c, depth, via)
                    via = ""
            fh = _child(el, "faultHandlers")
            for h in (fh if fh is not None else []):
                if _local(h) in ("catch", "catchAll"):
                    a = _act(f"{el.get('name', 'scope')} {_local(h)}" + (f" {h.get('faultName')}" if h.get("faultName") else ""),
                             f"bpel:{_local(h)}", "error", depth=depth)
                    self.acts.append(a)
                    self.line(a, depth, "fault")
                    for c in h:
                        self.node(c, depth + 1)
            return
        if ln == "flow":
            self.flow(el, depth, via)
            return
        if ln == "sequence":
            for c in el:
                if isinstance(c.tag, str) and _local(c) not in ("targets", "sources"):
                    self.node(c, depth, via)
                    via = ""
            return
        a = self.activity(el, depth)
        if a is None:
            return
        if a["cat"] != NOOP:
            self.acts.append(a)
        self.line(a, depth, via)
        # Bodies of composite activities
        if ln == "pick":
            for m in el:
                if _local(m) in ("onMessage", "onAlarm"):
                    via_m = self.entry_op(m)["label"] if _local(m) == "onMessage" else "onAlarm"
                    for c in m:
                        if isinstance(c.tag, str):
                            self.node(c, depth + 1, via_m)
                            via_m = ""
        elif ln == "if":
            branches = [("condition", el)] + [(_local(b), b) for b in el if _local(b) in ("elseif", "else")]
            for kind, b in branches:
                cond = _child(b, "condition")
                label = " ".join((cond.text or "").split()) if cond is not None else "else"
                for c in b:
                    if _local(c) not in ("condition", "elseif", "else", "targets", "sources") and isinstance(c.tag, str):
                        self.node(c, depth + 1, label)
        elif ln in ("forEach", "while", "repeatUntil"):
            for c in el:
                if _local(c) in ("scope", "flow", "sequence") or _local(c) in BPEL_ACT or _local(c) == "extensionActivity":
                    self.node(c, depth + 1)

    def flow(self, flow, depth: int, via: str):
        ltype = _link_types(flow)
        members = [c for c in flow if isinstance(c.tag, str) and _local(c) not in ("links", "targets", "sources")]
        info = []
        for m in members:
            inner = _unwrap(m)
            t1, s1 = _links_of(m)
            t2, s2 = _links_of(inner) if inner is not m else ([], [])
            info.append({"el": m, "name": inner.get("name") or _local(inner), "targets": t1 + t2, "sources": s1 + s2})
        by_link_to = {}
        for i in info:
            for t in i["targets"]:
                by_link_to[t] = i
        seen: set[int] = set()

        def label(link: str, cond: str) -> str:
            lt = ltype.get(link, "SUCCESS")
            if lt == "ERROR":
                return "error"
            if lt == "SUCCESSWITHNOCONDITION":
                return "otherwise"
            if lt == "SUCCESSWITHCONDITION" or cond:
                return cond or "condition"
            return ""

        def walk(i: dict, d: int, v: str):
            if id(i["el"]) in seen:
                self.lines.append("  " * d + f"- {'[' + v + '] ' if v else ''}↺ {i['name']}")
                return
            seen.add(id(i["el"]))
            before = len(self.acts)
            self.node(i["el"], d, v)
            owner = self.acts[before] if len(self.acts) > before else None
            outs = [(l, c) for l, c in i["sources"]]
            if owner is not None or outs:
                nm = owner["name"] if owner else i["name"]
                if any(ltype.get(l) == "ERROR" for l, _ in outs):
                    self.acts.append(_act(f"{nm} (error transition)", "error-transition", "error", depth=d))
                if any(ltype.get(l) in ("SUCCESSWITHCONDITION", "SUCCESSWITHNOCONDITION") or c for l, c in outs):
                    self.acts.append(_act(f"{nm} (conditional transitions)", "xpath-transition", "choice", depth=d))
                plain = [l for l, c in outs if ltype.get(l, "SUCCESS") == "SUCCESS" and not c]
                if len(plain) > 1:
                    self.acts.append(_act(f"{nm} (parallel transitions)", "parallel-transition", "parallel", depth=d))
            for l, c in outs:
                nxt = by_link_to.get(l)
                if nxt is not None:
                    walk(nxt, d + 1, label(l, c))

        roots = [i for i in info if not i["targets"]]
        for r in roots:
            walk(r, depth, via)
            via = ""
        for i in info:  # cycles / members only reachable from themselves
            if id(i["el"]) not in seen:
                walk(i, depth, "unreached")


def _plink_attrs(root, name: str) -> dict:
    pl = next((e for e in root.iter() if _local(e) == "partnerLink" and e.get("name") == name), None)
    return {etree.QName(k).localname: v for k, v in pl.attrib.items()} if pl is not None else {}


def _parse_bw6(root, services_by_process: dict) -> tuple[list[dict], list[str], dict]:
    pinfo = next((e for e in root.iter() if _local(e) == "ProcessInfo"), None)
    callable_ = (pinfo is not None and pinfo.get("callable", "").lower() == "true")
    plinks = _partner_links(root)
    pname = root.get("name", "")
    bound = services_by_process.get(pname, {})
    services = {}
    for pl, info in plinks.items():
        if info["kind"] != "own":
            continue
        svc_name = next((v for k, v in _plink_attrs(root, pl).items() if k == "service"), "") or pl
        services[pl] = bound.get(svc_name) or bound.get(pl) or (next(iter(bound.values())) if len(bound) == 1 else {})
    p = _BW6(root, plinks, callable_ and not bound, services)
    for c in root:
        if _local(c) in ("scope", "flow", "sequence") or _local(c) in BPEL_ACT or _local(c) == "extensionActivity":
            p.node(c, 0)
    iface = next((e for e in root.iter() if _local(e) == "ProcessInterface"), None)
    meta = {"pd_name": pname, "callable": callable_,
            "input": (iface.get("input") if iface is not None else "") or "",
            "output": (iface.get("output") if iface is not None else "") or ""}
    return p.acts, p.lines, meta


def _module_bwm(package_dir: Path) -> tuple[dict, dict, list[str]]:
    """module.bwm: process -> {service partnerLink -> binding}, component processes, module properties."""
    by_proc: dict[str, dict] = {}
    components: dict[str, str] = {}
    props: list[str] = []
    for f in sorted(package_dir.rglob("*.bwm")):
        try:
            root = etree.parse(str(f)).getroot()
        except etree.XMLSyntaxError:
            continue
        for e in root.iter():
            ln = _local(e)
            if ln == "property" and e.get("name") and _local(e.getparent()) == "composite":
                props.append(e.get("name"))
            if ln == "component" and e.get("name"):
                impl = next((d for d in e.iter() if _attr(d, "processName")), None)
                if impl is not None:
                    components[e.get("name")] = _attr(impl, "processName")
        for s in root:
            if _local(s) != "service" or not s.get("promote"):
                continue
            comp, _, svc = s.get("promote").partition("/")
            proc = components.get(comp)
            b = next((d for d in s.iter() if _local(d) == "binding"), None)
            if not proc or b is None:
                continue
            xt = _attr(b, "type").lower()
            path = "/".join(x.strip("/") for x in (_attr(b, "basePath"), _attr(b, "path")) if x.strip("/"))
            ops = []
            for o in b.iter():
                if isinstance(o.tag, str) and _local(o) == "operation":
                    ops.append({"operation": _attr(o, "operationName") or _attr(o, "name"), "method": _attr(o, "httpMethod"),
                                "params": [{"name": _attr(m, "parameterName"), "in": _attr(m, "parameterType"),
                                            "type": _attr(m, "dataType"), "required": _attr(m, "required") == "true"}
                                           for m in o.iter() if isinstance(m.tag, str) and _local(m) == "parameterMapping"],
                                "statuses": [_attr(r, "statusCode") for r in o.iter()
                                             if isinstance(r.tag, str) and _local(r) == "responseStatus" and _attr(r, "statusCode")]})
            by_proc.setdefault(proc, {})[svc or s.get("name")] = {
                "service": svc or s.get("name"), "kind": "rest" if "rest" in xt else "soap" if "soap" in xt else xt or "service",
                "path": "/" + path if path else "", "connector": _attr(b, "connector"),
                "descriptor": _attr(b, "implementation"),
                "methods": [o["method"] for o in ops if o["method"]], "operations": ops}
    return by_proc, components, props


# --------------------------------------------------------------------------- project files

def _service_name(path: Path, package_dir: Path) -> str:
    rel = path.relative_to(package_dir).with_suffix("")
    return ".".join(rel.parts)


def _process_files(package_dir: Path) -> list[Path]:
    return sorted(list(package_dir.rglob("*.process")) + list(package_dir.rglob("*.bwp")))


ARCHIVES = ("*.ear", "*.jar", "*.par", "*.zip")


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    root = dest.resolve()
    for m in zf.infolist():
        target = (dest / m.filename).resolve()
        if not str(target).startswith(str(root)):
            continue  # path traversal attempt: skip
        if m.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(m) as src, open(target, "wb") as out:
                out.write(src.read())


def _expand_archives(package_dir: Path, notes: list[str]) -> Path:
    """A deployment archive (EAR / module JAR / PAR / zip) instead of the project: unpack it
    (nested archives too, 3 levels) into .migration-staging/_tibco_unpacked/<name>/."""
    archives = [a for pat in ARCHIVES for a in sorted(package_dir.rglob(pat))]
    if not archives:
        return package_dir
    staging = Path(__file__).resolve().parent.parent / ".migration-staging" / "_tibco_unpacked" / package_dir.name
    for level in range(3):
        for a in archives:
            try:
                with zipfile.ZipFile(a) as zf:
                    _safe_extract(zf, staging / a.stem)
                notes.append(f"Unpacked {a.name}")
            except (zipfile.BadZipFile, OSError):
                notes.append(f"Could not unpack {a.name} (not a zip-format archive)")
        archives = [a for pat in ARCHIVES for a in sorted(staging.rglob(pat)) if not (a.parent / a.stem).is_dir()]
        if not archives:
            break
    return staging


def _resource_index(package_dir: Path) -> dict[str, dict]:
    """Shared resources by every name a process may use for them: BW5 project path
    ('/Shared/JDBC Connection.sharedjdbc') and BW6 dotted name ('orders.OrdersDB').
    Records kind, vendor (databases), global variables / module properties referenced and the
    configuration KEYS. Values are never read."""
    out: dict[str, dict] = {}
    for f in sorted(package_dir.rglob("*")):
        if not f.is_file():
            continue
        ext = f.suffix.lstrip(".")
        is_bw5 = bool(re.fullmatch(r"shared\w+|jobsharedvariable|httpProxy|rvtransport|id|adr3|serviceagent", ext))
        is_bw6 = ext.lower().endswith("resource")
        if not (is_bw5 or is_bw6):
            continue
        try:
            root = etree.parse(str(f)).getroot()
        except etree.XMLSyntaxError:
            continue
        rtype = _attr(root, "type") or ""
        key = (ext + " " + rtype).lower()
        kind = next((k for rx, k in RESOURCE_KIND if re.search(rx, key)), "other")
        keys, gvs, props, vendor = set(), set(), set(), ""
        for d in root.iter():
            if not isinstance(d.tag, str):
                continue
            if d.text and d.text.strip() and len(d) == 0:
                keys.add(_local(d))
                gvs.update(re.findall(r"%%([^%]+)%%", d.text))
            for k, v in d.attrib.items():
                ln = etree.QName(k).localname
                if ln not in ("type", "name", "id", "propName", "template"):
                    keys.add(ln)
                gvs.update(re.findall(r"%%([^%]+)%%", v))
            if _local(d) == "substitutionBindings" and d.get("propName"):
                props.add(d.get("propName"))
            drv = (d.get("dbDriver") or (d.text if _local(d).lower() == "driver" else "") or "").lower()
            if drv and not vendor:
                vendor = next((v for k, v in DB_VENDORS if k in drv), "")
        rel = "/" + "/".join(f.relative_to(package_dir).parts)
        name = root.get("name") or f.stem
        info = {"name": name, "file": rel, "kind": kind, "vendor": vendor, "keys": sorted(keys),
                "global_variables": sorted(gvs), "module_properties": sorted(props), "bw": "BW5" if is_bw5 else "BW6"}
        out[name] = info
        out[rel] = info
        parts = f.relative_to(package_dir).parts
        for i in range(len(parts)):  # BW5 refs are relative to the Designer project root
            out["/" + "/".join(parts[i:])] = info
        if is_bw6:
            out[_dotted("/".join(parts[1:]) if parts and parts[0].lower() == "resources" else rel).rsplit(".", 1)[0]] = info
    return out


def _missing_resource(ref: str) -> dict:
    """A resource referenced by an activity whose file isn't in the folder: kind from its extension."""
    ext = ref.rsplit(".", 1)[-1].lower() if "." in ref.rsplit("/", 1)[-1] else ""
    kind = next((k for rx, k in RESOURCE_KIND if ext and re.search(rx, ext)), "other")
    return {"name": ref, "file": "", "kind": kind, "vendor": "", "keys": [], "global_variables": [],
            "module_properties": [], "bw": "", "missing": True}


def _global_variables(package_dir: Path) -> tuple[list[str], list[str]]:
    """(names, password-typed names). BW5: folder below defaultVars is the name prefix
    (defaultVars/DB/defaultVars.substvar -> DB/URL). Values are never read."""
    names, secret = [], []
    for sv in sorted(package_dir.rglob("*.substvar")):
        try:
            root = etree.parse(str(sv)).getroot()
        except etree.XMLSyntaxError:
            continue
        parts = sv.relative_to(package_dir).parts
        prefix = ""
        if "defaultVars" in parts:
            sub = parts[parts.index("defaultVars") + 1:-1]
            prefix = "/".join(sub) + "/" if sub else ""
        for gv in root.iter():
            if _local(gv) != "globalVariable":
                continue
            n = re.sub(r"^//[^/]+//", "", _child_text(gv, "name"))   # application override of a module property
            if not n:
                continue
            full = prefix + n
            names.append(full)
            if _child_text(gv, "type").lower() == "password" or SECRET_KEY.search(n):
                secret.append(full)
    return sorted(set(names)), sorted(set(secret))


def _java_index(package_dir: Path) -> dict[str, dict]:
    """Java sources in the project: FQCN -> {file, packages imported that identify a system, uses}."""
    out = {}
    for f in sorted(package_dir.rglob("*.java")):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        pkg = re.search(r"^\s*package\s+([\w.]+)\s*;", text, re.M)
        imports = re.findall(r"^\s*import\s+(?:static\s+)?([\w.]+)", text, re.M)
        uses, pkgs = [], []
        for imp in imports:
            for rx, tech in JAVA_TECH:
                if re.search(rx, imp):
                    if tech not in uses:
                        uses.append(tech)
                    root_pkg = ".".join(imp.split(".")[:3])
                    if root_pkg not in pkgs:
                        pkgs.append(root_pkg)
        fq = f"{pkg.group(1)}.{f.stem}" if pkg else f.stem
        out[fq] = {"file": str(f.relative_to(package_dir)), "uses": uses, "packages": pkgs}
    return out


def _service_agents(package_dir: Path) -> dict[str, dict]:
    """BW5 Service Agents: implementing process path -> {agent, wsdl, operation}."""
    out = {}
    for f in sorted(package_dir.rglob("*.serviceagent")):
        text = f.read_text(encoding="utf-8", errors="replace")
        try:
            root = etree.fromstring(text.encode("utf-8"))
        except etree.XMLSyntaxError:
            root = None
        wsdl = next(iter(re.findall(r"[^<>\"']+\.wsdl", text)), "")
        if root is not None:
            for d in root.iter():
                vals = [d.text or ""] + list(d.attrib.values())
                for v in vals:
                    if v.strip().endswith(".process"):
                        op = ""
                        for anc in [d] + list(d.iterancestors()):
                            if _local(anc).lower() == "operation" and anc.get("name"):
                                op = anc.get("name")
                                break
                        out[_dotted(v.strip())] = {"agent": root.get("name") or f.stem, "wsdl": wsdl, "operation": op}
        else:
            for v in re.findall(r"[^<>\"']+\.process", text):
                out[_dotted(v)] = {"agent": f.stem, "wsdl": wsdl, "operation": ""}
    return out


# --------------------------------------------------------------------------- package

def parse_package(package_dir: Path, entry_points: list[str] | None = None) -> ir_mod.IntegrationIR:
    if not package_dir.exists():
        raise FileNotFoundError(f"Project directory not found: {package_dir}")

    ir = ir_mod.IntegrationIR(source_platform="tibco", source_id=package_dir.name, business_name=package_dir.name)
    notes: list[str] = []
    files = _process_files(package_dir)
    if not files:
        package_dir = _expand_archives(package_dir, notes)
        files = _process_files(package_dir)
    if not files:
        hint = ""
        if any(package_dir.rglob("*.dat")):
            hint = (" A *.dat file was found: BW 5 projects saved in the single-file (XML repository) format must be "
                    "saved in multi-file format in TIBCO Designer first.")
        ir.unresolved_questions.append(
            "No *.process (BW 5) or *.bwp (BW 6) files found — nothing to migrate, or this isn't a "
            "BusinessWorks project directory. Export the complete project, not individual files." + hint)
        ir_mod.score_dimension(ir, "artifacts", "red", "no process files")
        ir.complexity.rollup()
        return ir

    services_by_process, components, module_props = _module_bwm(package_dir)
    java_classes = _java_index(package_dir)
    jar_classes: dict[str, str] = {}
    for j in sorted(package_dir.rglob("*.jar")):
        try:
            with zipfile.ZipFile(j) as zf:
                for n in zf.namelist():
                    if n.endswith(".class") and "$" not in n:
                        jar_classes.setdefault(n[:-6].replace("/", "."), str(j.relative_to(package_dir)))
        except (zipfile.BadZipFile, OSError):
            continue
    java_libs = sorted(str(j.relative_to(package_dir)) for j in package_dir.rglob("*.jar")
                       if any(p.lower() in ("lib", "libs", "jars") for p in j.relative_to(package_dir).parts[:-1]))
    agents = _service_agents(package_dir)
    resources = _resource_index(package_dir)

    parsed: dict[str, list[dict]] = {}
    outlines: dict[str, list[str]] = {}
    metas: dict[str, dict] = {}
    paths: dict[str, Path] = {}
    aliases: dict[str, str] = {}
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
            acts, lines, meta = _parse_bw6(root, services_by_process)
            versions.add("BW6")
        else:
            acts, lines, meta = _parse_bw5(root)
            versions.add("BW5")
        parsed[svc], outlines[svc], metas[svc] = acts, lines, meta
        if meta.get("pd_name"):
            aliases[_dotted(meta["pd_name"])] = svc
        # BW5 refs are relative to the Designer project root (the folder holding vcrepo.dat).
        rel = f.relative_to(package_dir).with_suffix("").parts
        for i in range(len(rel)):
            aliases.setdefault(".".join(rel[i:]), svc)

    names = set(parsed)

    # BW5 Service Agent operations and BW6 module.bwm components/services are entry points.
    for ref, ag in agents.items():
        svc = _resolve_ref(ref, names, aliases)
        if svc in parsed and not any(a["starter"] for a in parsed[svc]):
            parsed[svc].insert(0, _act(f"Service Agent {ag['agent']}", "com.tibco.plugin.soap.ServiceAgent", "starter_listener",
                                       True, {k: v for k, v in (("wsdl", ag["wsdl"]), ("operation", ag["operation"])) if v},
                                       service={"kind": "soap", "operation": ag["operation"], "wsdl": ag["wsdl"]}))
            outlines[svc] = [f"- STARTER_LISTENER \"Service Agent {ag['agent']}\" (SOAP operation {ag['operation'] or '?'})"] + \
                ["  " + ln for ln in outlines[svc]]
    component_procs = {_resolve_ref(p, names, aliases) for p in components.values()}

    # Call graph in the shape build_consolidation expects (INVOKE steps carrying SERVICE).
    graph_steps: dict[str, list[dict]] = {}
    for svc, acts in parsed.items():
        graph_steps[svc] = []
        for a in acts:
            if a["cat"] == "call_process" and a["cfg"]["process_ref"]:
                a["resolved"] = _resolve_ref(a["cfg"]["process_ref"], names, aliases)
                graph_steps[svc].append({"type": "INVOKE", "name": a["resolved"], "attrs": {"SERVICE": a["resolved"]}})
            elif a["cat"] == "call_process":
                ir.unresolved_questions.append(f"{svc}: Call Process activity '{a['name']}' has no resolvable process reference.")

    called = {s["attrs"]["SERVICE"] for steps in graph_steps.values() for s in steps if s["attrs"]["SERVICE"] in names}
    starter_procs = sorted(s for s, acts in parsed.items() if any(a["starter"] for a in acts))
    uncalled = sorted(s for s in names if s not in called)
    entries = ([_resolve_ref(e, names, aliases) for e in entry_points] if entry_points
               else sorted(set(starter_procs) | set(uncalled) | (component_procs & names)))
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
            integ["trigger_detail"] = ""
            continue
        s = st["summary"]
        svc_b = st.get("service") or {}
        if st["cat"] == "starter_schedule":
            integ["trigger"], integ["is_listener"] = "schedule", False
            every = " ".join(x for x in (s.get("timeInterval") or s.get("TimeInterval", ""),
                                         s.get("intervalUnit") or s.get("FrequencyIndex", "")) if x)
            integ["trigger_detail"] = f"schedule — {st['type'].split('.')[-1]}" + (f" every {every}" if every else "")
        elif st["cat"] == "starter_file":
            integ["trigger"], integ["is_listener"] = "file", False
            integ["trigger_detail"] = f"file — {st['type'].split('.')[-1]}" + (f" {s.get('fileName', '')}" if s.get("fileName") else "")
        else:
            integ["trigger"], integ["is_listener"] = "listener", True
            if svc_b.get("operations"):
                integ["operations"] = [{k: o[k] for k in ("method", "path", "operation", "service", "params", "statuses")}
                                       for o in svc_b["operations"]]
            if svc_b.get("kind") == "rest":
                integ["trigger_detail"] = "api — " + "; ".join(o["label"] for o in svc_b.get("operations", []))
            elif svc_b.get("kind") == "soap" or "soap" in st["type"].lower():
                integ["trigger_detail"] = f"soap — operation {s.get('operation') or svc_b.get('operation') or '?'}" + \
                                          (f" ({s.get('wsdl') or svc_b.get('wsdl')})" if s.get("wsdl") or svc_b.get("wsdl") else "")
            elif "http" in st["type"].lower():
                pd = metas.get(integ["entry_service"], {}).get("pd_name", "")
                integ["trigger_detail"] = f"http — HTTP Receiver on /{_dotted(pd).replace('.', '/')}" if pd else "http — HTTP Receiver"
            else:
                integ["trigger_detail"] = f"listener — {st['type'].split('.')[-1]}" + (
                    f" {s.get('destination') or s.get('destinationName')}" if s.get("destination") or s.get("destinationName") else "")
    if len(cons.get("integrations", [])) == 1:
        i0 = cons["integrations"][0]
        t = {"schedule": "schedule", "file": "file", "listener": "listener"}.get(i0["trigger"], "manual")
        ir.trigger = ir_mod.Trigger(type=t, configuration={"starter": i0["trigger_activity"], "detail": i0.get("trigger_detail", "")})

    worst = {d: "green" for d in ("orchestration", "transformation", "connectivity", "transactions", "artifacts")}
    reasons = {d: [] for d in worst}
    seen_resources: set[str] = set()
    seen_unknown: set[str] = set()
    used_resources: dict[str, dict] = {}
    java_by_class: dict[tuple, dict] = {}
    for svc, acts in parsed.items():
        for i, a in enumerate(acts):
            if a["cat"] == NOOP:
                continue
            ir_type, target, dim, tier = TIBCO_MAP[a["cat"]]
            step_id = f"{svc}#{i}:{a['cat'].upper()}"
            cfg = {"tibco_activity_type": a["type"], "boomi_target": target, "source_service": svc,
                   "boomi_component": svc_map.get(svc, ""), "activity_name": a["name"]}
            res_infos = [resources.get(r) or resources.get(_dotted(r)) or _missing_resource(r) for r in a["cfg"]["resources"]]
            if a["cfg"]["resources"]:
                cfg["resources"] = a["cfg"]["resources"]
            kinds = sorted({ri["kind"] for ri in res_infos if ri})
            if kinds:
                cfg["resource_kinds"] = kinds
            vend = sorted({ri["vendor"] for ri in res_infos if ri and ri["vendor"]})
            if vend:
                cfg["database_vendor"] = vend[0]
            ir.steps.append(ir_mod.Step(id=step_id, type=ir_type, config=cfg, source_locator=f"{paths[svc]}#{a['name']}"))
            ir_mod.merge_traceability(ir, source_ref=str(paths[svc]), ir_ref=step_id)

            if a["cat"] == "call_process" and a.get("resolved"):
                cfg["calls_service"] = a["resolved"]
                cfg["calls_component"] = svc_map.get(a["resolved"], "")
                if a.get("spawn"):
                    cfg["spawn"] = True
                    ir.unresolved_questions.append(
                        f"Call Process '{a['name']}' in {svc} is spawned (asynchronous) — the plan uses a Process Call with "
                        f"wait=false or a queue hand-off; confirm the caller does not need the result.")
                if a["resolved"] not in names:
                    ir.connections.append(ir_mod.ConnectorOperation(logical_name=a["cfg"]["process_ref"], connector="external-service-or-adapter"))
            elif a["cat"] in ("db", "messaging", "http_soap", "file", "mail", "adapter"):
                res_name = next((ri["name"] for ri in res_infos if ri and ri["kind"] not in ("state", "security", "data-format")), "")
                ir.connections.append(ir_mod.ConnectorOperation(
                    logical_name=res_name or f"{svc}:{a['name']}", connector=a["cat"],
                    endpoint=a["summary"].get("path") or a["summary"].get("destination") or a["summary"].get("destinationName"),
                    operation=a["summary"].get("httpMethod") or a["summary"].get("operation")))
            for b in a.get("bindings", []):
                ir.mappings.append(ir_mod.Mapping(source=f"{svc}:{b['source']}", target=f"{a['name']}/{b['target']}",
                                                  functions=[b["kind"]] + ([f"for-each {b['loop']}"] if b["loop"] else []),
                                                  condition=b["condition"] or None))
            if a["cat"] in ("mapper", "parse_render") and not a.get("bindings") and not a["type"].startswith("bpel:assign"):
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
                cls = a["summary"].get("className", "")
                src = java_classes.get(cls) if cls else None
                if src:
                    cfg["java_source"] = src["file"]
                    if src["uses"]:
                        cfg["java_uses"] = src["uses"]
                        cfg["system"] = f"{src['uses'][0]} (via {cls.rsplit('.', 1)[-1]})"   # = its IR connection
                key_j = (svc, cls or a["name"])
                jb = java_by_class.setdefault(key_j, {"acts": [], "methods": [], "src": src, "cls": cls})
                jb["acts"].append(a["name"])
                if a["summary"].get("methodName") and a["summary"]["methodName"] not in jb["methods"]:
                    jb["methods"].append(a["summary"]["methodName"])
            if a["cat"] == "command":
                ir.unresolved_questions.append(f"'{a['name']}' in {svc} runs an operating-system or engine command — "
                                               f"requires manual algorithm review: port it to a connector or script.")
            if a["cat"] == "adapter":
                ir.unresolved_questions.append(f"Adapter activity '{a['name']}' ({a['type']}) in {svc} — built-in service of an "
                                               f"ActiveEnterprise adapter: use the matching Boomi connector (check /marketplace).")
            if a["cat"] == "checkpoint":
                ir.unresolved_questions.append(f"Checkpoint in {svc}: Boomi has no direct equivalent; recovery must be redesigned.")
            for r, ri in zip(a["cfg"]["resources"], res_infos):
                key = ri["name"]
                used_resources[key] = ri
                if key in seen_resources:
                    continue
                seen_resources.add(key)
                if ri["kind"] == "state":
                    ir.unresolved_questions.append(
                        f"Shared variable '{key}' (engine-wide state used by {svc}) — Boomi keeps no memory between "
                        f"executions: a job variable becomes a Dynamic Process Property; a shared variable a persisted "
                        f"Process Property, Document Cache or Cross Reference table.")
                elif ri["kind"] in ("data-format", "java", "http-listener"):
                    continue
                else:
                    gv = ri.get("global_variables", []) + ri.get("module_properties", [])
                    ir.unresolved_questions.append(
                        f"Shared resource '{key}' ({ri['kind']}{', ' + ri['vendor'] if ri['vendor'] else ''}"
                        + (", file not in the project" if ri.get("missing") else "") + ")"
                        + " — endpoints/credentials are not migrated; the Boomi connection will use <PLACEHOLDER_*> values"
                        + (f" (source variables: {', '.join(gv)})" if gv else "") + ".")
            if a["cat"] == "shared_var" and not a["cfg"]["resources"] and a["type"] not in seen_unknown:
                seen_unknown.add(a["type"])
                ir.unresolved_questions.append(
                    f"Shared variable / process context activity '{a['name']}' ({a['type'].split('.')[-1]}) in {svc} — "
                    f"becomes a Dynamic Process Property (job scope) or persisted Process Property (engine scope).")
            if ir_mod.TIER_RANK[tier] > ir_mod.TIER_RANK[worst[dim]]:
                worst[dim] = tier
                reasons[dim] = []
            if tier == worst[dim] and tier != "green":
                reasons[dim].append(a["cat"])

    # Java activities: one finding per class, with its source, the libraries and what it reaches.
    for (svc, cls), jb in java_by_class.items():
        acts_ = ", ".join(f"'{x}'" for x in jb["acts"])
        meth = f" (methods {', '.join(jb['methods'])})" if jb["methods"] else ""
        if jb["src"]:
            uses = jb["src"]["uses"]
            ir.unresolved_questions.append(
                f"Java activities {acts_} in {svc} call class '{cls}'{meth} — requires manual algorithm review: port the core "
                f"algorithm. Source: {jb['src']['file']}"
                + (f"; it reaches {', '.join(uses)} through {', '.join(jb['src']['packages'])}" if uses else "")
                + (f"; libraries: {', '.join(java_libs)}" if java_libs else "")
                + (". Confirm a Boomi connector exists for it (/marketplace); otherwise a Groovy script with the "
                   "library as a Custom Library." if uses else "."))
            for u in uses:
                name_ = f"{u} (via {cls.rsplit('.', 1)[-1]})"
                if name_ not in {c.logical_name for c in ir.connections}:
                    ir.connections.append(ir_mod.ConnectorOperation(logical_name=name_, connector=f"custom-java ({u})",
                                                                    operation=", ".join(jb["methods"]) or None))
                    worst["connectivity"] = "amber" if worst["connectivity"] == "green" else worst["connectivity"]
                    if worst["connectivity"] == "amber":
                        reasons["connectivity"].append(f"{u} via Java")
        elif cls and cls in jar_classes:
            ir.unresolved_questions.append(
                f"Java activities {acts_} in {svc} call class '{cls}'{meth}, compiled in {jar_classes[cls]} with no source "
                f"in the project — requires manual algorithm review: get its source or documentation and port the core algorithm.")
        elif cls:
            ir.unresolved_questions.append(
                f"Java class '{cls}'{meth} used by {acts_} in {svc} is not in this project (no source under src/) — "
                f"BLOCKER: add its source (or the jar and its documentation), or describe what each method does.")
        else:
            ir.unresolved_questions.append(f"Java activity {acts_} in {svc} requires manual algorithm review — port the core algorithm.")

    for svc in cons.get("recursive_services", []):
        worst["orchestration"] = "red"
        reasons["orchestration"] = [f"recursive process {svc}"]
    for dim, tier in worst.items():
        why = ", ".join(sorted(set(reasons[dim]))) if reasons[dim] else f"{len(parsed)} process(es) parsed, nothing notable"
        ir_mod.score_dimension(ir, dim, tier, why)

    # Listener connectors of REST / SOAP service bindings (module.bwm) are used too.
    for binds in services_by_process.values():
        for b in binds.values():
            ri = resources.get(b.get("connector", ""))
            if ri:
                used_resources[ri["name"]] = ri
    # Resources nobody references are ignored (listed so the architect sees it).
    for ri in {id(v): v for v in resources.values()}.values():
        if ri["name"] not in used_resources and ri["kind"] not in ("security",):
            ir.unresolved_questions.append(
                f"Shared resource file {ri['file']} ({ri['kind']}) is in the folder but not referenced by any process — ignored.")

    # Connections from shared resources (one per resource, with what the source tells us)
    seen_conn = {c.logical_name for c in ir.connections}
    for key, ri in sorted(used_resources.items()):
        if ri["kind"] in ("state", "security", "data-format", "java", "http-listener") or ri["name"] in seen_conn:
            continue   # an HTTP listener is Boomi's shared web server / API Gateway, not a connection
        ir.connections.append(ir_mod.ConnectorOperation(
            logical_name=ri["name"], connector=ri["kind"] + (f" ({ri['vendor']})" if ri["vendor"] else ""),
            secret_ref="<PLACEHOLDER_CONNECTION_SECRET>"))
        seen_conn.add(ri["name"])
    cons["shared_resources"] = {k: v for k, v in used_resources.items()}

    # Global variables / module properties -> process properties (names only, never values)
    gvars, secret_gv = _global_variables(package_dir)
    allv_raw = sorted(set(gvars) | set(module_props))
    engine = sorted(v for v in allv_raw if ENGINE_VAR.match(v))
    allv = [v for v in allv_raw if not ENGINE_VAR.match(v)]
    if engine:
        cons["engine_variables"] = engine
    if allv:
        cons["global_variables"] = allv
        cons["secret_variables"] = secret_gv
        ir.unresolved_questions.append(
            f"Global variables {', '.join(allv[:8])}{'…' if len(allv) > 8 else ''} → Boomi process properties; "
            f"values are environment-specific and become <PLACEHOLDER_PROCESS_PROPERTY_VALUE>"
            + (f" ({len(secret_gv)} of them hold credentials: encrypted environment extensions)" if secret_gv else "") + ".")

    # Contracts: schema files, service descriptors, process input / output
    for ext, fmt in (("*.xsd", "xml"), ("*.wsdl", "xml"), ("*.dtd", "xml"), ("*.aeschema", "xml"),
                     ("*.json", "json"), ("*.yaml", "json"), ("*.yml", "json")):
        for sf in sorted(package_dir.rglob(ext)):
            rel = sf.relative_to(package_dir)
            if fmt == "json" and not any(p.lower() in ("service descriptors", "servicedescriptors", "schemas") for p in rel.parts):
                continue
            ir.contracts.append(ir_mod.DataContract(name=_service_name(sf, package_dir), format=fmt, schema_ref=str(rel)))
    for proc, binds in services_by_process.items():
        for b in binds.values():
            for o in b.get("operations", []):
                if not o["params"]:
                    continue
                ps = ", ".join(f"{p['name']}{'*' if p['required'] else ''} ({p['in'].lower() or 'param'}, {p['type'] or '?'})"
                               for p in o["params"])
                ir.contracts.append(ir_mod.DataContract(
                    name=f"{o['method']} {b['path']} parameters: {ps}" + (f"; responses {', '.join(o['statuses'])}" if o["statuses"] else ""),
                    format="json", schema_ref=b.get("descriptor") or None))
    for svc, meta in metas.items():
        for io in ("input", "output"):
            v = meta.get(io)
            if v:
                ir.contracts.append(ir_mod.DataContract(
                    name=f"{svc} ({io})", format="xml",
                    schema_ref=(f"{paths[svc].name}: inline pd:{'startType' if io == 'input' else 'endType'}" if v is True else str(v))))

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
    if components:
        for i in cons.get("integrations", []):
            if i["entry_service"] not in component_procs and i.get("trigger", "").startswith("none"):
                ir.unresolved_questions.append(
                    f"Process '{i['entry_service']}' is neither a module component nor called by another process in this "
                    f"module: it is unused here or called from another module — confirm it is in scope.")

    cons["bw_versions"] = sorted(versions)
    cons["process_outlines"] = outlines
    cons["module_components"] = sorted(components.values())
    if notes:
        cons["notes"] = notes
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
        for n in c.get("notes", []):
            print(f"  note: {n}")
        print(f"  Consolidation: {len(c['integrations'])} integration process(es), {len(c['shared_subprocesses'])} common subprocess(es)")
        for i in c["integrations"]:
            print(f"    PROCESS {i['process']} [{i.get('trigger_detail') or i.get('trigger', '')}] <- {i['source_flow_count']} source process(es); "
                  f"calls: {', '.join(i['calls_shared']) or '-'}")
        for sp in c["shared_subprocesses"]:
            print(f"    SUBPROCESS {sp['process']} used by {', '.join(sp['used_by'])}")
        if c.get("shared_resources"):
            print("  Shared resources: " + ", ".join(sorted({f"{v['name']} [{v['kind']}{'/' + v['vendor'] if v['vendor'] else ''}]"
                                                             for v in c["shared_resources"].values()})))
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
