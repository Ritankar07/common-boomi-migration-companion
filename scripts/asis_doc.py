"""
asis_doc.py — as-is documentation of the legacy source, from the analysis IR (/as-is-doc).

Documents the source exactly as it is today (not the Boomi design), for any source platform:
  as-is-overview.md          the source, its integrations, a landscape diagram, shared logic,
                             connections, complexity and open points
  as-is-<MAIN_x>.md          per integration: trigger, a simple flow diagram (Mermaid), the
                             steps, ingress / egress, downstream application calls, error
                             handling and open points
With --drawio (only when the architect asks for it), editable draw.io diagrams:
  as-is-<MAIN_x>.drawio      pages: Data flow, Orchestration, Ingress-Egress, Downstream calls
  as-is-landscape.drawio     all integrations and the systems they touch

Usage:
  python scripts/asis_doc.py --flow-name <plan-key>
  python scripts/asis_doc.py --flow-name <plan-key> --integration MAIN_CreateOrder --drawio
  python scripts/asis_doc.py --flow-name <plan-key> --drawio --views dataflow,orchestration

Output: .migration-staging/<plan-key>/AsIs/ (Step 0 copies each interface's files to
migration-output/<folder>/Documentations/as-is/). Read-only against the source.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import html
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import boomi_common as common

VIEWS = ["dataflow", "orchestration", "ingress-egress", "downstream"]
VIEW_TITLE = {"dataflow": "Data flow", "orchestration": "Orchestration", "ingress-egress": "Ingress-Egress",
              "downstream": "Downstream calls"}

PROTOCOLS = [  # (label, regex over the step's text)
    ("Schedule", r"\bschedul|\btimer\b|\bcron\b|startup"),
    ("SOAP", r"\bsoap|wsdl|web ?service\b"),
    ("HTTP / REST", r"ws(input|reply|request)|http(input|reply|request|receiver)|rest(request|input)|\bhttps?\b|\brest\b|webhook|\bapi\b|requests\.|httpclient|resttemplate|webclient|feign|fetch\("),
    ("Database", r"jdbc|database|\bsql\b|\bdb\b|repository|stored proc|\bjpa\b|entitymanager|sqlalchemy|dbcontext|select |insert |update "),
    ("Messaging", r"mq(input|output|get|reply)|\bjms\b|\bmq\b|queue|topic|kafka|amqp|rabbit|service ?bus|\bsqs\b|\bsns\b|event ?stream|publish|subscribe|\bnats\b|\bmqtt\b"),
    ("File / FTP", r"file(input|output|read)|\bs?ftp\b|\bfile\b|disk|\bcsv\b|blob|\bs3\b"),
    ("Mail", r"\bmail\b|smtp|imap|pop3|email"),
    ("Salesforce", r"salesforce|\bsfdc\b"),
    ("SAP", r"\bsap\b|idoc|\bbapi\b|\brfc\b"),
]


@dataclass
class Node:
    nid: str
    step: dict
    role: str
    title: str
    detail: str
    depth: int = 0
    label: str = ""          # branch label (case value) when this node is one alternative of a decision
    children: list = field(default_factory=list)


# ------------------------------------------------------------------------------- step reading
def _blob(step: dict) -> str:
    c = step.get("config") or {}
    keys = ("node_type", "webmethods_step", "tibco_activity_type", "boomi_target", "boomi_shape", "io",
            "adaptor", "trigger", "celigo", "evidence", "calls_service", "name", "activity_name")
    return " ".join([str(step.get("type", ""))] + [str(c.get(k, "")) for k in keys]).lower()


def role_of(step: dict, first: bool) -> str:
    t, b = str(step.get("type", "")).lower(), _blob(step)
    nt = (str((step.get("config") or {}).get("node_type", "")) + " " + str(step.get("id", "")).split(":")[-1]).lower()
    if t == "trigger" or (first and re.search(r"input|starter|listener|timer|schedul|receiver|subscriber", nt + " " + b)):
        return "trigger"
    if re.search(r"reply|return documents|response", nt + " " + t):
        return "reply"
    if t in ("error",) or re.search(r"\b(catch|throw|exception|try)\b", t + " " + nt):
        return "error"
    if t in ("decision", "branch", "route", "router", "choice") or re.search(r"filter|routetolabel|route|switch|choice|xpath-transition|branch", nt + " " + t):
        return "decision"
    if t in ("loop", "repeat") or re.search(r"\bloop|repeat|for-?each|iterate|group\b", t + " " + nt):
        return "loop"
    if t in ("map", "transform") or re.search(r"\bmap(per)?\b|compute|transform|xslt|mapping", t + " " + nt):
        return "map"
    if t in ("sequence",):
        return "sequence"
    if t == "load" or re.search(r"output|insert|upsert|send|publish|write|put orders|import", nt + " " + t):
        return "egress"
    if t == "extract" or re.search(r"\bread|query|select|fetch|export\b", nt + " " + t):
        return "ingress"
    if t in ("invoke", "call") or re.search(r"invoke|request|call", nt + " " + t):
        return "call"
    return "step"


def title_of(step: dict) -> str:
    c = step.get("config") or {}
    for k in ("name", "activity_name", "label", "node_label", "calls_service", "esql_module",
              "tdd_step", "description", "summary", "text", "evidence"):
        if c.get(k):
            s = str(c[k])
            return s if len(s) <= 70 else s[:67] + "..."
    if c.get("verb") or c.get("path"):
        return f"{c.get('verb', '')} {c.get('path', '')}".strip()
    if c.get("trigger"):
        return f"{c['trigger']}" + (f" {c.get('schedule')}" if c.get("schedule") else "")
    tail = str(step.get("id", "")).split(":")[-1]
    return tail or str(step.get("type", "step"))


def detail_of(step: dict) -> str:
    c = step.get("config") or {}
    bits = []
    for k in ("webmethods_step", "node_type", "tibco_activity_type", "adaptor", "io", "evidence", "endpoint",
              "schedule", "verb", "path", "condition", "label"):
        v = c.get(k)
        if v and str(v) not in bits:
            bits.append(f"{k.replace('_', ' ')}: {v}")
    if isinstance(c.get("map"), dict):
        m = c["map"]
        bits.append(f"map: {len(m.get('copies', []))} copies, {len(m.get('sets', []))} sets, "
                    f"{len(m.get('transformers', []))} transformers")
    return "; ".join(bits)[:220]


SYSTEMS: dict[str, str] = {}   # logical system name -> connector type, from the IR's connections


def set_systems(ir: dict) -> None:
    SYSTEMS.clear()
    for c in ir.get("connections") or []:
        if c.get("logical_name"):
            SYSTEMS[str(c["logical_name"])] = " ".join(str(c.get(k) or "") for k in ("connector", "endpoint"))


def _text_protocol(text: str) -> str:
    for label, rx in PROTOCOLS:
        if re.search(rx, text.lower()):
            return label
    return "Application"


def protocol_of(step: dict, extra: str = "") -> str:
    """From the SOURCE only: the boomi_* keys describe the future Boomi design, not the as-is.
    A system the source itself declares (IR connections, e.g. a TDD Systems table) wins."""
    cfg = step.get("config") or {}
    named = str(cfg.get("system") or "")
    if named in SYSTEMS:
        return _text_protocol(SYSTEMS[named])
    blob_src = " ".join(str(v) for k, v in cfg.items() if not str(k).startswith("boomi_") and isinstance(v, str))
    for sysname, conn in SYSTEMS.items():
        if re.search(rf"\b{re.escape(sysname)}\b", blob_src, re.I):
            return _text_protocol(conn)
    c = {k: v for k, v in cfg.items() if not str(k).startswith("boomi_")}
    b = " ".join([str(step.get("type", "")), str(step.get("id", "")), extra, json.dumps(c).lower()[:800]]).lower()
    for label, rx in PROTOCOLS:
        if re.search(rx, b):
            return label
    return "Application"


def system_of(step: dict) -> str:
    c = step.get("config") or {}
    blob_src = " ".join(str(v) for k, v in c.items() if not str(k).startswith("boomi_") and isinstance(v, str))
    if not c.get("system"):
        for sysname in SYSTEMS:
            if re.search(rf"\b{re.escape(sysname)}\b", blob_src, re.I):
                return sysname
    for k in ("endpoint", "system", "destination", "queue", "table", "url"):
        if c.get(k):
            return str(c[k])[:80]
    if c.get("io") or c.get("evidence"):
        return f"{protocol_of(step)} ({c.get('evidence') or c.get('io')})"[:80]
    return f"{protocol_of(step)}: {title_of(step)}"[:80]


def is_external(step: dict, role: str, internal_services: set[str]) -> bool:
    c = step.get("config") or {}
    if role in ("ingress", "egress"):
        return True
    if role != "call":
        return False
    cs = str(c.get("calls_service", ""))
    if cs and (cs in internal_services or cs.replace(":", ".") in internal_services):
        return False
    if cs.startswith("pub.") or cs.startswith("wm."):
        return False      # webMethods built-ins: not an application call
    return bool(c.get("io") or c.get("evidence") or c.get("adaptor") or c.get("endpoint") or c.get("system")
                or re.search(r"request|output|adapter|http|soap|jdbc|jms", _blob(step)))


# ------------------------------------------------------------------------------- model
def load_ir(flow: str) -> dict:
    p = common.plan_dir(flow) / "source-ir.json"
    if not p.exists():
        raise FileNotFoundError(f"{p} not found: run /analyze first")
    return json.loads(p.read_text(encoding="utf-8"))


def integrations(ir: dict) -> list[dict]:
    cons = ir.get("consolidation") or {}
    ints = [i for i in cons.get("integrations", []) if i.get("kind", "integration") == "integration"] or cons.get("integrations", [])
    if not ints:
        ints = [{"process": f"MAIN_{common.safe_name(ir.get('source_id', 'Integration'))}",
                 "trigger": (ir.get("trigger") or {}).get("type", "")}]
    return ints


def _norm(name: object) -> str:
    s = re.sub(r"\.(process|bwp|flow|msgflow|subflow)$", "", str(name or "").strip(), flags=re.I)
    return re.sub(r"[:/\\]", ".", s)


def steps_for(ir: dict, integ: dict, single: bool) -> list[dict]:
    """The integration's steps in execution order: the entry service's flow, with each called
    source item's steps expanded under the step that calls it (one level deeper)."""
    process = integ["process"]
    st = [s for s in ir.get("steps", []) if (s.get("config") or {}).get("boomi_component") == process]
    if not st and single:
        st = list(ir.get("steps", []))
    groups: dict[str, list[dict]] = {}
    for s in st:
        groups.setdefault(str((s.get("config") or {}).get("source_service") or ""), []).append(s)
    entry = integ.get("entry_service") or integ.get("entry")
    if len(groups) < 2 or entry not in groups:
        return st
    out: list[dict] = []
    seen: set[str] = set()

    def expand(svc: str, base: int) -> None:
        seen.add(svc)
        for s in groups[svc]:
            c = dict(s.get("config") or {})
            c["depth"] = base + int(c.get("depth") or 0)
            out.append({**s, "config": c})
            callee = _norm(c.get("calls_service") or c.get("process_ref") or "")
            hit = next((g for g in groups if g not in seen and callee and _norm(g) == callee), None)
            if hit:
                expand(hit, c["depth"] + 1)

    expand(entry, 0)
    for g in groups:                     # anything not reached from the entry keeps its place at the end
        if g not in seen:
            expand(g, 0)
    return out


def build_tree(steps: list[dict], internal: set[str]) -> tuple[list[Node], list[Node]]:
    flat, roots, stack = [], [], []
    for i, s in enumerate(steps):
        c = s.get("config") or {}
        n = Node(f"n{i}", s, role_of(s, i == 0), title_of(s), detail_of(s), int(c.get("depth") or 0),
                 str(c.get("label") or ""))
        n.external = is_external(s, n.role, internal)  # type: ignore[attr-defined]
        flat.append(n)
        while stack and stack[-1].depth >= n.depth:
            stack.pop()
        (stack[-1].children if stack else roots).append(n)
        stack.append(n)
    return roots, flat


def edges_from_tree(roots: list[Node]) -> list[tuple[str, str, str]]:
    edges: list[tuple[str, str, str]] = []

    def seq(nodes: list[Node], preds: list[Node], first_label: str = "") -> list[Node]:
        lbl = first_label
        for n in nodes:
            for p in preds:
                edges.append((p.nid, n.nid, lbl))
            lbl = ""
            if n.children and n.role == "decision":
                tails: list[Node] = []
                for ch in n.children:
                    tails += seq([ch], [n], ch.label or ch.title)
                preds = tails or [n]
            elif n.children:
                preds = seq(n.children, [n])
            else:
                preds = [n]
        return preds

    seq(roots, [])
    return edges


def edges_from_wiring(flat: list[Node]) -> list[tuple[str, str, str]] | None:
    """IIB: node terminals wired by name ('out→Compute', 'failure→Log')."""
    if not any((n.step.get("config") or {}).get("wired") for n in flat):
        return None
    by_name = {str(n.step.get("id", "")).split(":")[-1]: n for n in flat}
    by_name.update({n.title: n for n in flat})
    edges = []
    for n in flat:
        for w in (n.step.get("config") or {}).get("wired") or []:
            term, _, target = str(w).partition("→")
            t = by_name.get(target.strip())
            if t:
                edges.append((n.nid, t.nid, "" if term.strip() in ("out", "") else term.strip()))
    return edges


# ------------------------------------------------------------------------------- Mermaid
def _mq(text: str) -> str:
    """Text for a quoted Mermaid label: Mermaid's own entity codes, no pipes or line breaks."""
    text = re.sub(r"\s+", " ", str(text))[:90]
    for ch, code in (("#", "#35;"), ('"', "#quot;"), ("<", "#lt;"), (">", "#gt;"), ("|", "/")):
        text = text.replace(ch, code)
    return text


MERMAID_SHAPE = {"trigger": ('(["', '"])'), "reply": ('(["', '"])'), "decision": ('{"', '"}'),
                 "loop": ('[["', '"]]'), "map": ('[/"', '"/]'), "error": ('>"', '"]'),
                 "sequence": ('["', '"]')}


def mermaid_flow(flat: list[Node], edges: list[tuple[str, str, str]]) -> str:
    L = ["```mermaid", "flowchart TD"]
    for n in flat:
        if getattr(n, "external", False):
            o, c = ('[("', '")]') if protocol_of(n.step) == "Database" else ('[["', '"]]')
        else:
            o, c = MERMAID_SHAPE.get(n.role, ('["', '"]'))
        L.append(f"  {n.nid}{o}{_mq(f'{n.role}: {n.title}')}{c}")
    for a, b, lbl in edges:
        L.append(f'  {a} -->|"{_mq(lbl)}"| {b}' if lbl else f"  {a} --> {b}")
    L.append("```")
    return "\n".join(L)


# ------------------------------------------------------------------------------- draw.io
class Page:
    def __init__(self, name: str) -> None:
        self.name, self.cells, self.n = name, [], 0

    def node(self, text: str, x: float, y: float, w: float = 180, h: float = 56, style: str = "") -> str:
        self.n += 1
        cid = f"v{self.n}"
        style = style or "rounded=1;whiteSpace=wrap;html=1;fillColor=#f5f5f5;strokeColor=#666666;"
        self.cells.append(f'<mxCell id="{cid}" value="{html.escape(text, quote=True)}" style="{style}" vertex="1" parent="1">'
                          f'<mxGeometry x="{x:.0f}" y="{y:.0f}" width="{w:.0f}" height="{h:.0f}" as="geometry"/></mxCell>')
        return cid

    def edge(self, a: str, b: str, text: str = "", dashed: bool = False) -> None:
        self.n += 1
        style = "edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=block;endFill=1;" + ("dashed=1;" if dashed else "")
        self.cells.append(f'<mxCell id="e{self.n}" value="{html.escape(text, quote=True)}" style="{style}" edge="1" parent="1" '
                          f'source="{a}" target="{b}"><mxGeometry relative="1" as="geometry"/></mxCell>')

    def xml(self, idx: int) -> str:
        return (f'<diagram id="p{idx}" name="{html.escape(self.name, quote=True)}"><mxGraphModel grid="1" gridSize="10" '
                f'guides="1" connect="1" arrows="1" page="1" pageWidth="1654" pageHeight="1169"><root>'
                f'<mxCell id="0"/><mxCell id="1" parent="0"/>{"".join(self.cells)}</root></mxGraphModel></diagram>')


STYLE = {
    "trigger": "ellipse;whiteSpace=wrap;html=1;fillColor=#d5e8d4;strokeColor=#82b366;",
    "reply": "ellipse;whiteSpace=wrap;html=1;fillColor=#d5e8d4;strokeColor=#82b366;",
    "decision": "rhombus;whiteSpace=wrap;html=1;fillColor=#fff2cc;strokeColor=#d6b656;",
    "loop": "shape=process;whiteSpace=wrap;html=1;fillColor=#e1d5e7;strokeColor=#9673a6;",
    "map": "shape=parallelogram;perimeter=parallelogramPerimeter;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;",
    "error": "rounded=1;whiteSpace=wrap;html=1;fillColor=#f8cecc;strokeColor=#b85450;",
    "external": "rounded=1;whiteSpace=wrap;html=1;fillColor=#ffe6cc;strokeColor=#d79b00;",
    "database": "shape=cylinder3;whiteSpace=wrap;html=1;boundedLbl=1;size=12;fillColor=#ffe6cc;strokeColor=#d79b00;",
    "integration": "rounded=1;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;fontStyle=1;",
    "note": "text;html=1;align=left;verticalAlign=top;whiteSpace=wrap;fontSize=11;",
}


def _sys_style(step: dict) -> str:
    return STYLE["database"] if protocol_of(step) == "Database" else STYLE["external"]


def page_orchestration(flat: list[Node], edges: list[tuple[str, str, str]], title: str) -> Page:
    pg = Page("Orchestration")
    pg.node(f"<b>{title}</b> - as-is orchestration", 40, 10, 600, 30, STYLE["note"])
    # layered layout: longest-path layer from the edges, columns within a layer
    layer = {n.nid: 0 for n in flat}
    for _ in range(len(flat)):
        changed = False
        for a, b, _l in edges:
            if layer[b] < layer[a] + 1 and layer[a] + 1 <= len(flat):
                layer[b] = layer[a] + 1
                changed = True
        if not changed:
            break
    cols: dict[int, int] = {}
    ids = {}
    for n in flat:
        lv = layer[n.nid]
        col = cols.get(lv, 0)
        cols[lv] = col + 1
        style = (_sys_style(n.step) if getattr(n, "external", False) else STYLE.get(n.role, ""))
        h = 80 if n.role == "decision" else 56
        ids[n.nid] = pg.node(f"<b>{n.role}</b><br>{n.title}", 60 + col * 240, 60 + lv * 110, 200, h, style)
    for a, b, lbl in edges:
        pg.edge(ids[a], ids[b], lbl)
    return pg


def _io_lists(flat: list[Node], integ: dict) -> tuple[list[tuple[str, Node | None]], list[tuple[str, Node]], list[Node]]:
    ingress: list[tuple[str, Node | None]] = []
    trig = [n for n in flat if n.role == "trigger"]
    for n in trig:
        n.trigger_text = str(integ.get("trigger") or "")  # type: ignore[attr-defined]
        ingress.append((f"Trigger: {integ.get('trigger') or n.title}", n))
    if not trig and integ.get("trigger"):
        ingress.append((f"Trigger: {integ['trigger']}", None))
    ingress += [(f"Reads: {system_of(n.step)}", n) for n in flat if n.role == "ingress"]
    egress = [(f"Writes: {system_of(n.step)}", n) for n in flat if n.role == "egress"]
    egress += [(f"Replies: {n.title}", n) for n in flat if n.role == "reply"]
    calls = [n for n in flat if getattr(n, "external", False)]
    return ingress, egress, calls


def page_dataflow(flat, integ, contracts, title) -> Page:
    pg = Page("Data flow")
    pg.node(f"<b>{title}</b> - as-is data flow" + (f"<br>Contracts: {', '.join(contracts)}" if contracts else ""), 40, 10, 700, 40, STYLE["note"])
    ingress, egress, _ = _io_lists(flat, integ)
    mid = pg.node(f"<b>{title}</b><br>{len(flat)} steps", 420, 160, 220, 90, STYLE["integration"])
    for i, (lbl, n) in enumerate(ingress):
        sid = pg.node(lbl, 60, 80 + i * 90, 260, 56, _sys_style(n.step) if n else STYLE["trigger"])
        pg.edge(sid, mid, contracts[0] if contracts and i == 0 else "")
    for i, (lbl, n) in enumerate(egress):
        tid = pg.node(lbl, 740, 80 + i * 90, 260, 56, _sys_style(n.step) if n.role != "reply" else STYLE["reply"])
        pg.edge(mid, tid, contracts[-1] if contracts and i == 0 else "")
    maps = [n for n in flat if n.role == "map"]
    if maps:
        mp = pg.node("<b>Transformations</b><br>" + "<br>".join(m.title for m in maps[:6]), 420, 300, 220, 30 + 16 * min(6, len(maps)), STYLE["map"])
        pg.edge(mid, mp, "", dashed=True)
    return pg


def page_ingress_egress(flat, integ, title) -> Page:
    pg = Page("Ingress-Egress")
    pg.node(f"<b>{title}</b> - ingress (left) and egress (right), by protocol", 40, 10, 700, 30, STYLE["note"])
    ingress, egress, _ = _io_lists(flat, integ)
    mid = pg.node(f"<b>{title}</b>", 420, 160, 220, 70, STYLE["integration"])
    for i, (lbl, n) in enumerate(ingress):
        proto = protocol_of(n.step, getattr(n, "trigger_text", "")) if n else protocol_of({}, lbl)
        sid = pg.node(f"<b>{proto}</b><br>{lbl}", 60, 80 + i * 90, 280, 60, STYLE["trigger"] if n is None or n.role == "trigger" else _sys_style(n.step))
        pg.edge(sid, mid, "in")
    for i, (lbl, n) in enumerate(egress):
        tid = pg.node(f"<b>{protocol_of(n.step)}</b><br>{lbl}", 740, 80 + i * 90, 280, 60, STYLE["reply"] if n.role == "reply" else _sys_style(n.step))
        pg.edge(mid, tid, "out")
    return pg


def page_downstream(flat, integ, title) -> Page:
    pg = Page("Downstream calls")
    _, _, calls = _io_lists(flat, integ)
    pg.node(f"<b>{title}</b> - downstream application calls, in call order ({len(calls)})", 40, 10, 700, 30, STYLE["note"])
    mid = pg.node(f"<b>{title}</b>", 80, 80 + max(0, len(calls) - 1) * 45, 220, 70, STYLE["integration"])
    for i, n in enumerate(calls):
        tid = pg.node(f"<b>{protocol_of(n.step)}</b><br>{system_of(n.step)}", 520, 60 + i * 90, 320, 60, _sys_style(n.step))
        pg.edge(mid, tid, f"{i + 1}. {n.role}: {n.title}"[:60])
    if not calls:
        pg.node("No downstream application calls found in the source.", 380, 100, 320, 40, STYLE["note"])
    return pg


def write_drawio(path: Path, pages: list[Page]) -> None:
    body = "".join(p.xml(i) for i, p in enumerate(pages))
    path.write_text(f'<mxfile host="Common Boomi Migration Companion" type="device">{body}</mxfile>\n', encoding="utf-8")


# ------------------------------------------------------------------------------- Markdown
def _cell(s: object) -> str:
    return str(s).replace("|", "/").replace("\n", " ")


def integration_md(ir: dict, integ: dict, flat: list[Node], edges, contracts: list[str]) -> str:
    name = integ["process"]
    ingress, egress, calls = _io_lists(flat, integ)
    L = [f"# As-is: {name}", "",
         f"Source platform: **{ir.get('source_platform', '')}** - entry: `{integ.get('entry_service') or integ.get('entry') or ir.get('source_id', '')}`"
         f" - trigger: {integ.get('trigger_detail') or integ.get('trigger') or (ir.get('trigger') or {}).get('type', '') or 'see the flow'}", "",
         "This documents the legacy source as it runs today. The Boomi design is in the migration blueprint.", ""]
    if integ.get("inlined_services") or integ.get("calls_shared"):
        L += [f"- Source items in this integration: {', '.join(integ.get('inlined_services') or []) or '-'}",
              f"- Shared logic it calls: {', '.join(integ.get('calls_shared') or []) or '-'}", ""]
    L += ["## Flow", "", mermaid_flow(flat, edges), "",
          "## Steps", "", "| # | Step | Kind | Source detail | Source location |", "|---|---|---|---|---|"]
    for i, n in enumerate(flat, 1):
        loc = str(n.step.get("source_locator") or "").split("/")[-1]
        L.append(f"| {i} | {'&nbsp;&nbsp;' * n.depth}{_cell(n.title)} | {n.role} | {_cell(n.detail)} | {_cell(loc)} |")
    L += ["", "## Ingress and egress", "", "| Direction | Endpoint | Protocol |", "|---|---|---|"]
    for lbl, n in ingress:
        L.append(f"| in | {_cell(lbl)} | {protocol_of(n.step, getattr(n, 'trigger_text', '')) if n else protocol_of({}, lbl)} |")
    for lbl, n in egress:
        L.append(f"| out | {_cell(lbl)} | {protocol_of(n.step)} |")
    L += ["", "## Downstream application calls", ""]
    if calls:
        L += ["| Order | Call | Protocol | Target |", "|---|---|---|---|"]
        L += [f"| {i} | {_cell(n.title)} | {protocol_of(n.step)} | {_cell(system_of(n.step))} |" for i, n in enumerate(calls, 1)]
    else:
        L.append("None found in the source.")
    errs = [n for n in flat if n.role == "error"]
    L += ["", "## Error handling", ""]
    L += ([f"- {n.title}: {n.detail}" for n in errs] if errs else
          ["No explicit error handling found in the source flow" + (f" (scope: {ir['errors'].get('catch_scope')})" if (ir.get("errors") or {}).get("catch_scope") else ".")])
    if contracts:
        L += ["", "## Data contracts", "", ", ".join(contracts)]
    short = name.replace("MAIN_", "")
    open_q = [q for q in ir.get("unresolved_questions", []) if short.lower() in q.lower() or name in q]
    if open_q:
        L += ["", "## Open points from the analysis", ""] + [f"- {q}" for q in open_q]
    return "\n".join(L) + "\n"


def overview_md(ir: dict, rows: list[dict], key: str) -> str:
    cons = ir.get("consolidation") or {}
    L = [f"# As-is documentation - {key}", "",
         f"Source platform: **{ir.get('source_platform', '')}**, artifact `{ir.get('source_id', '')}`. "
         "Generated from the analysis; it describes the legacy source, not the Boomi design.", "",
         "| Integration | Trigger | Steps | Downstream calls | Complexity |", "|---|---|---|---|---|"]
    tier = (ir.get("complexity") or {}).get("tier", "")
    for r in rows:
        L.append(f"| [{r['name']}](as-is-{r['name']}.md) | {_cell(r['trigger'])} | {r['steps']} | {r['calls']} | {tier} |")
    L += ["", "## Landscape", "", "```mermaid", "flowchart LR"]
    sys_ids: dict[str, str] = {}
    for i, r in enumerate(rows):
        L.append(f'  i{i}["{_mq(r["name"])}"]')
        for direction, sysname in r["systems"]:
            if sysname not in sys_ids:
                sys_ids[sysname] = f"s{len(sys_ids)}"
                L.append(f'  {sys_ids[sysname]}[("{_mq(sysname)}")]')
            sid = sys_ids[sysname]
            L.append(f"  {sid} --> i{i}" if direction == "in" else f"  i{i} --> {sid}")
    L += ["```", ""]
    shared = cons.get("shared_subprocesses") or []
    if shared:
        L += ["## Shared logic (used by 2+ integrations)", "", "| Shared item | Used by |", "|---|---|"]
        for s in shared:
            L.append(f"| {_cell(s.get('process') or s.get('name'))} | {_cell(', '.join(s.get('used_by', []) or []))} |")
        L.append("")
    if ir.get("connections"):
        L += ["## Connections", "", "| Name | Connector | Endpoint |", "|---|---|---|"]
        L += [f"| {_cell(c.get('logical_name'))} | {_cell(c.get('connector'))} | {_cell(c.get('endpoint') or '-')} |" for c in ir["connections"]]
        L.append("")
    dims = (ir.get("complexity") or {}).get("dimensions") or {}
    if dims:
        L += ["## Complexity", "", "| Dimension | Tier | Reason |", "|---|---|---|"]
        L += [f"| {k} | {v.get('tier')} | {_cell(v.get('reason'))} |" for k, v in dims.items()]
        L.append("")
    L += [f"Field mappings found in the source: {len(ir.get('mappings', []))}."]
    if ir.get("unresolved_questions"):
        L += ["", "## Open points from the analysis", ""] + [f"- {q}" for q in ir["unresolved_questions"]]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------- main
def generate(key: str, only: list[str] | None, drawio: bool, views: list[str]) -> list[Path]:
    ir = load_ir(key)
    set_systems(ir)
    out = common.plan_dir(key).parent / "AsIs"
    out.mkdir(parents=True, exist_ok=True)
    cons = ir.get("consolidation") or {}
    internal = set((cons.get("service_to_component") or {}).keys())
    ints = integrations(ir)
    single = len(ints) == 1
    contracts = [c.get("name") for c in ir.get("contracts", []) if c.get("name")]
    written, rows, land = [], [], Page("Landscape")
    for idx, integ in enumerate(ints):
        name = integ["process"]
        roots, flat = build_tree(steps_for(ir, integ, single), internal)
        edges = edges_from_wiring(flat) or edges_from_tree(roots)
        ingress, egress, calls = _io_lists(flat, integ)
        rows.append({"name": name, "trigger": integ.get("trigger") or (flat[0].title if flat and flat[0].role == "trigger" else "-"),
                     "steps": len(flat), "calls": len(calls),
                     "systems": [("in", system_of(n.step)) for _, n in ingress if n and n.role != "trigger"]
                                + [("out", system_of(n.step)) for _, n in egress if n.role != "reply"]
                                + [("out", system_of(n.step)) for n in calls if n.role == "call"]})
        if only and name not in only:
            continue
        md = out / f"as-is-{name}.md"
        md.write_text(integration_md(ir, integ, flat, edges, contracts), encoding="utf-8")
        written.append(md)
        if drawio:
            pages = []
            for v in views:
                pages.append({"dataflow": lambda: page_dataflow(flat, integ, contracts, name),
                              "orchestration": lambda: page_orchestration(flat, edges, name),
                              "ingress-egress": lambda: page_ingress_egress(flat, integ, name),
                              "downstream": lambda: page_downstream(flat, integ, name)}[v]())
            p = out / f"as-is-{name}.drawio"
            write_drawio(p, pages)
            written.append(p)
    ov = out / "as-is-overview.md"
    ov.write_text(overview_md(ir, rows, key), encoding="utf-8")
    written.insert(0, ov)
    if drawio:
        sys_ids: dict[str, str] = {}
        land.node(f"<b>{key}</b> - as-is landscape", 40, 10, 600, 30, STYLE["note"])
        for i, r in enumerate(rows):
            iid = land.node(f"<b>{r['name']}</b><br>{r['trigger']}", 460, 60 + i * 100, 240, 64, STYLE["integration"])
            for direction, sysname in r["systems"]:
                if sysname not in sys_ids:
                    x = 60 if direction == "in" else 880
                    sys_ids[sysname] = land.node(sysname, x, 60 + len(sys_ids) * 80, 280, 56, STYLE["external"])
                (land.edge(sys_ids[sysname], iid) if direction == "in" else land.edge(iid, sys_ids[sysname]))
        p = out / "as-is-landscape.drawio"
        write_drawio(p, [land])
        written.append(p)
    common.log_activity("asis_doc", {"plan_key": key, "files": [f.name for f in written], "drawio": drawio})
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--flow-name", required=True, help="plan key (as used by /analyze)")
    ap.add_argument("--integration", action="append", help="limit to these MAIN_ integrations")
    ap.add_argument("--drawio", action="store_true", help="also write editable draw.io diagrams")
    ap.add_argument("--views", default=",".join(VIEWS), help=f"draw.io pages, any of {','.join(VIEWS)}")
    a = ap.parse_args()
    views = [v.strip() for v in a.views.split(",") if v.strip()]
    bad = [v for v in views if v not in VIEWS]
    if bad:
        print(f"ERROR: unknown view(s) {bad}; choose from {VIEWS}", file=sys.stderr)
        return 1
    try:
        files = generate(a.flow_name, a.integration, a.drawio, views)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    for f in files:
        print(f"Written: {f.relative_to(common.REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
