"""
iib_msgflow_parser.py — parse an IIB/ACE .msgflow file (EMF/XMI XML) into a simple
node/connection graph, and propose the Boomi shape for each node.

.msgflow files are XMI documents. Nodes appear as <nodes> elements with an xmi:type like
"ComIbmMQInput.msgnode:FCMComposite_1" or "ComIbmJavaCompute.msgnode:FCMComposite_1", plus a
"translation" child holding the display name. Connections appear as <connections> elements
referencing source/target node IDs and terminal names.

This is a best-effort structural parser aimed at feeding the scoring/blueprint pipeline —
not a full EMF/XMI implementation. It degrades gracefully (marks a node "unrecognized-type"
rather than throwing) so /analyze can still report on the rest of a flow if one node is
unusual.

Usage:
    python scripts/iib_msgflow_parser.py path/to/Flow.msgflow
    python scripts/iib_msgflow_parser.py path/to/Flow.msgflow --json
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lxml import etree

# Map the tail of the xmi:type attribute (after the last '.') to a canonical node-type key.
# e.g. "ComIbmMQInput.msgnode:FCMComposite_1" -> "MQInput"
NODE_TYPE_PATTERN = re.compile(r"ComIbm([A-Za-z]+?)(?:\.msgnode)?[:.]")

# Canonical node type -> proposed Boomi shape, and difficulty tier, per copilot-instructions.md
NODE_TYPE_TO_BOOMI = {
    "MQInput": ("Connector Listener (Start Shape, MQ)", "green"),
    "HTTPInput": ("Connector Listener (Start Shape, HTTP)", "green"),
    "SOAPInput": ("Connector Listener (Start Shape, SOAP)", "green"),
    "Compute": ("Map Shape / Data Process Shape (depends on ESQL)", "green"),
    "Filter": ("Decision Shape", "green"),
    "RouteToLabel": ("Route Shape / Decision chain", "amber"),
    "JavaCompute": ("Map / Groovy Script / Data Process / Custom Extension (depends on code)", "amber"),
    "MQOutput": ("Connector Shape (Send, MQ)", "green"),
    "HTTPRequest": ("Connector Shape (Send, HTTP Client)", "green"),
    "SOAPRequest": ("Connector Shape (Send, Web Services Client)", "green"),
    "TryCatch": ("Try/Catch Shape", "green"),
    "Collector": ("Data Process Shape (custom) — verify aggregation semantics", "red"),
    "Aggregate": ("Data Process Shape (custom) — verify aggregation semantics", "red"),
    "Database": ("Connector Shape (Database)", "green"),
    "FlowOrder": ("Sequential shape ordering (structural, no direct shape)", "green"),
    "Label": ("Structural marker — no Boomi shape", "green"),
    "SubFlow": ("Sub-process invocation", "amber"),
    # inputs / triggers
    "JMSInput": ("Connector Listener (Start Shape, JMS)", "green"),
    "FileInput": ("Disk V2 / FTP / SFTP listen or scheduled get (Start Shape)", "green"),
    "FTEInput": ("MFT / file listener (Start Shape)", "green"),
    "TimeoutNotification": ("Process schedule (Start Shape)", "green"),
    "WSInput": ("Connector Listener (Start Shape, HTTP)", "green"),
    "RESTInput": ("Connector Listener (Start Shape, HTTP / API Service)", "green"),
    "KafkaConsumer": ("Event Streams listen (Start Shape)", "green"),
    "MQGet": ("MQ connector GET (mid-flow)", "amber"),
    # outputs / requests
    "MQReply": ("Return Documents / MQ reply (ReplyToQ)", "green"),
    "HTTPReply": ("Return Documents (listener response)", "green"),
    "WSReply": ("Return Documents (listener response)", "green"),
    "WSRequest": ("Connector Shape (Send, HTTP Client)", "green"),
    "SOAPReply": ("Return Documents (listener response)", "green"),
    "RESTRequest": ("Connector Shape (Send, HTTP Client)", "green"),
    "JMSOutput": ("Connector Shape (Send, JMS)", "green"),
    "FileOutput": ("Disk V2 / FTP / SFTP connector (send)", "green"),
    "FTEOutput": ("MFT connector (send)", "green"),
    "KafkaProducer": ("Event Streams produce", "green"),
    "EmailOutput": ("Mail connector", "green"),
    "DatabaseRoute": ("Database connector + Decision", "amber"),
    "DatabaseRetrieve": ("Database connector (select)", "green"),
    "DatabaseInput": ("Database listen / scheduled poll (Start Shape)", "amber"),
    "SAPRequest": ("SAP connector", "green"),
    "SAPInput": ("SAP listener", "amber"),
    # routing / transformation / control
    "Route": ("Route / Decision (XPath filters per terminal)", "green"),
    "Label": ("Structural marker (RouteToLabel target) — no Boomi shape", "green"),
    "Mapping": ("Map Shape (graphical .map → Boomi Map)", "green"),
    "MSLMapping": ("Map Shape (graphical .map → Boomi Map)", "green"),
    "XslMqsi": ("Map Shape / XSLT Data Process", "amber"),
    "Validate": ("Cleanse / Decision + Exception (schema validation)", "green"),
    "ResetContentDescriptor": ("Profile change (structural) — handled by Map / profiles", "green"),
    "Throw": ("Exception Shape", "green"),
    "Trace": ("Notify Shape (metadata only)", "green"),
    "Passthru": ("Structural (no shape)", "green"),
    "FlowOrder": ("Branch Shape (ordered paths)", "green"),
    "Sequence": ("Flow Control / ordering design", "amber"),
    "Resequence": ("Ordering design — no direct equivalent", "red"),
    "AggregateControl": ("Branch + document combine — redesign aggregation", "red"),
    "AggregateRequest": ("Branch + document combine — redesign aggregation", "red"),
    "AggregateReply": ("Branch + document combine — redesign aggregation", "red"),
    "GlobalCacheGet": ("Document Cache lookup", "amber"),
}

# Node attributes worth carrying into the IR (never credentials). Matched case-insensitively.
SAFE_PROPS = re.compile(r"(?i)^(queueName|queueManagerName|replyToQ|URLSpecifier|URLSuffix|httpMethod|"
                        r"urlSelector|webServiceURL|path|operation|dataSource|connectDatasourceBeforeFlowStarts|"
                        r"filterExpression|labelName|computeExpression|javaClass|statement|"
                        r"messageDomainProperty|messageSetProperty|messageTypeProperty|messageFormatProperty|"
                        r"inputDirectory|outputDirectory|filenamePattern|outputFilename|destinationQueueName|"
                        r"topic|topicName|bootstrapServers|timeoutInterval|uniqueIdentifier|"
                        r"transactionMode|validateMaster|parserXmlnscBuildTreeUsingXMLSchema|mappingExpression|"
                        r"routingExpression|distributionMode|rotationCount|retryThreshold|backoutQueue)$")
INPUT_TYPES = {"MQInput", "HTTPInput", "SOAPInput", "JMSInput", "FileInput", "FTEInput", "TimeoutNotification",
               "WSInput", "RESTInput", "KafkaConsumer", "DatabaseInput", "SAPInput"}
REPLY_TYPES = {"HTTPReply", "SOAPReply", "MQReply", "WSReply"}


@dataclass
class MsgflowNode:
    node_id: str
    name: str
    raw_type: str
    canonical_type: str
    boomi_shape: str
    tier: str
    esql_module: str | None = None
    java_class: str | None = None
    properties: dict = field(default_factory=dict)
    subflow_ref: str | None = None


@dataclass
class MsgflowConnection:
    source_node: str
    source_terminal: str
    target_node: str
    target_terminal: str


@dataclass
class MsgflowGraph:
    flow_name: str
    nodes: list[MsgflowNode] = field(default_factory=list)
    connections: list[MsgflowConnection] = field(default_factory=list)
    unrecognized_types: list[str] = field(default_factory=list)
    is_subflow: bool = False
    user_properties: list[str] = field(default_factory=list)


def _canonical_type(xmi_type: str) -> str:
    m = NODE_TYPE_PATTERN.search(xmi_type)
    if m:
        return m.group(1)
    # User subflows: "com/acme/Audit.subflow:FCMComposite_1" or "Audit.msgflow:FCMComposite_1"
    if re.search(r"\.(subflow|msgflow):", xmi_type):
        return "SubFlow"
    if re.search(r"FCMSource|FCMInput", xmi_type):
        return "SubflowInput"
    if re.search(r"FCMSink|FCMOutput", xmi_type):
        return "SubflowOutput"
    return xmi_type


def _subflow_ref(xmi_type: str) -> str | None:
    m = re.match(r"([\w/.\-]+)\.(subflow|msgflow):", xmi_type or "")
    return m.group(1).replace("/", ".") if m else None


def parse_msgflow(path: Path) -> MsgflowGraph:
    tree = etree.parse(str(path))
    root = tree.getroot()
    ns = {k: v for k, v in root.nsmap.items() if k}

    graph = MsgflowGraph(flow_name=path.stem)

    # Nodes: elements named "nodes" carrying an xmi:type attribute.
    for node_el in root.iter():
        tag = etree.QName(node_el).localname
        if tag != "nodes":
            continue
        xmi_type = node_el.get("{http://www.omg.org/XMI}type") or node_el.get("xmi:type") or ""
        canonical = _canonical_type(xmi_type)
        node_id = node_el.get("{http://www.omg.org/XMI}id") or node_el.get("xmi:id") or ""

        # Display name is usually on a nested "translation" element's "text" attribute,
        # falling back to a "name"/"nodeLabel" property.
        name = node_el.get("nodeLabel") or node_el.get("name") or canonical
        for child in node_el.iter():
            if etree.QName(child).localname == "translation":
                text = child.get("text")
                if text:
                    name = text
                    break

        if canonical in ("SubflowInput", "SubflowOutput"):
            boomi_shape, tier = ("Subprocess Passthrough Start" if canonical == "SubflowInput" else "Return Documents"), "green"
            graph.is_subflow = True
        else:
            boomi_shape, tier = NODE_TYPE_TO_BOOMI.get(
                canonical, ("Unrecognized — manual review required", "red")
            )
            if canonical not in NODE_TYPE_TO_BOOMI:
                graph.unrecognized_types.append(canonical)
        props = {k.split("}")[-1]: v for k, v in node_el.attrib.items() if SAFE_PROPS.match(k.split("}")[-1])}

        esql_module = node_el.get("computeExpression") or None
        if esql_module:
            # Typically formatted like "esql://routine/#PackageName.ModuleName.Main"
            esql_module = esql_module.split("#")[-1] if "#" in esql_module else esql_module

        java_class = node_el.get("javaClass") or None

        graph.nodes.append(
            MsgflowNode(
                node_id=node_id,
                name=name,
                raw_type=xmi_type,
                canonical_type=canonical,
                boomi_shape=boomi_shape,
                tier=tier,
                esql_module=esql_module,
                java_class=java_class,
                properties=props,
                subflow_ref=_subflow_ref(xmi_type) if canonical == "SubFlow" else None,
            )
        )

    # Connections: elements named "connections" with sourceNode/targetNode attributes.
    for conn_el in root.iter():
        tag = etree.QName(conn_el).localname
        if tag != "connections":
            continue
        graph.connections.append(
            MsgflowConnection(
                source_node=conn_el.get("sourceNode", ""),
                source_terminal=conn_el.get("sourceTerminalName", ""),
                target_node=conn_el.get("targetNode", ""),
                target_terminal=conn_el.get("targetTerminalName", ""),
            )
        )

    graph.is_subflow = graph.is_subflow or path.suffix == ".subflow"
    # User-defined properties (become Boomi process properties).
    for el in root.iter():
        ln = etree.QName(el).localname if isinstance(el.tag, str) else ""
        if ln in ("propertyDescriptor", "attributes") and (el.get("describedAttribute") or el.get("name")):
            nm = el.get("describedAttribute") or el.get("name")
            if nm and nm.startswith("Property.") is False and nm not in graph.user_properties:
                graph.user_properties.append(nm)
    return graph


def outline(graph: MsgflowGraph) -> list[str]:
    """Execution-order tree: walk from input nodes along wired terminals."""
    by_id = {n.node_id: n for n in graph.nodes}
    outs: dict[str, list[MsgflowConnection]] = {}
    targets = set()
    for c in graph.connections:
        outs.setdefault(c.source_node, []).append(c)
        targets.add(c.target_node)
    starts = [n.node_id for n in graph.nodes if n.canonical_type in INPUT_TYPES or n.canonical_type == "SubflowInput"]
    starts += [n.node_id for n in graph.nodes if n.node_id not in targets and n.node_id not in starts
               and n.canonical_type not in ("Label",)]
    lines, seen = [], set()

    def desc(n: MsgflowNode) -> str:
        extra = []
        for k in ("queueName", "URLSpecifier", "path", "dataSource", "filterExpression", "labelName", "inputDirectory", "topicName"):
            if n.properties.get(k):
                extra.append(f"{k}={n.properties[k]}")
        if n.esql_module:
            extra.append(f"ESQL {n.esql_module}")
        if n.java_class:
            extra.append(f"Java {n.java_class}")
        if n.subflow_ref:
            extra.append(f"subflow {n.subflow_ref}")
        return f"{n.canonical_type} \"{n.name}\"" + (f" ({'; '.join(extra)})" if extra else "") + f"  → {n.boomi_shape}"

    def walk(nid: str, depth: int, via: str):
        n = by_id.get(nid)
        if not n:
            return
        term = f"[{via}] " if via else ""
        if nid in seen:
            lines.append("  " * depth + f"- {term}↺ {n.name} (already shown)")
            return
        seen.add(nid)
        lines.append("  " * depth + f"- {term}{desc(n)}")
        for c in sorted(outs.get(nid, []), key=lambda c: (c.source_terminal != "OutTerminal.out", c.source_terminal)):
            walk(c.target_node, depth + 1, c.source_terminal.replace("OutTerminal.", ""))

    for st in starts:
        walk(st, 0, "")
    return lines


def graph_to_dict(graph: MsgflowGraph) -> dict:
    return {
        "flow_name": graph.flow_name,
        "nodes": [asdict(n) for n in graph.nodes],
        "connections": [asdict(c) for c in graph.connections],
        "unrecognized_types": sorted(set(graph.unrecognized_types)),
        "is_subflow": graph.is_subflow,
        "user_properties": graph.user_properties,
    }


def print_summary(graph: MsgflowGraph) -> None:
    print(f"Flow: {graph.flow_name}")
    print(f"  Nodes: {len(graph.nodes)}   Connections: {len(graph.connections)}")
    for n in graph.nodes:
        extra = ""
        if n.esql_module:
            extra += f"  [ESQL: {n.esql_module}]"
        if n.java_class:
            extra += f"  [Java: {n.java_class}]"
        print(f"    - {n.name} ({n.canonical_type}) -> {n.boomi_shape} [{n.tier}]{extra}")
    if graph.unrecognized_types:
        print(f"  Unrecognized node types (flagged RED): {sorted(set(graph.unrecognized_types))}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("msgflow_path", type=Path)
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of a summary")
    args = parser.parse_args()

    if not args.msgflow_path.exists():
        print(f"File not found: {args.msgflow_path}", file=sys.stderr)
        return 1

    graph = parse_msgflow(args.msgflow_path)

    if args.json:
        print(json.dumps(graph_to_dict(graph), indent=2))
    else:
        print_summary(graph)
    return 0


if __name__ == "__main__":
    sys.exit(main())
