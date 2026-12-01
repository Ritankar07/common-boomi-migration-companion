"""
iib_dfdl_parser.py — parse a DFDL-annotated .xsd schema into a field structure hint for a
Boomi Flat File Profile, and score its migration complexity.

DFDL schemas are standard XSD with dfdl: namespace annotations describing the *physical*
representation of non-XML data (fixed-width, delimited, binary/COBOL-copybook-derived).
This parser extracts the logical field tree plus the physical-format hints Boomi's Flat
File Profile needs (length, delimiter, encoding), and flags anything it can't resolve.

Usage:
    python scripts/iib_dfdl_parser.py path/to/Schema.xsd
    python scripts/iib_dfdl_parser.py path/to/Schema.xsd --json
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lxml import etree

XSD_NS = "http://www.w3.org/2001/XMLSchema"
DFDL_NS = "http://www.ogf.org/dfdl/dfdl-1.0/"


@dataclass
class DfdlField:
    name: str
    xsd_type: str
    length_kind: str | None = None
    length: str | None = None
    separator: str | None = None
    encoding: str | None = None
    children: list["DfdlField"] = field(default_factory=list)


@dataclass
class DfdlSchemaAssessment:
    schema_name: str
    source_file: str
    format_kind: str  # "fixed-width" | "delimited" | "binary" | "unknown"
    fields: list[DfdlField] = field(default_factory=list)
    max_nesting_depth: int = 0
    tier: str = "green"
    rationale: list[str] = field(default_factory=list)


def _dfdl_attr(el, local_name: str) -> str | None:
    return el.get(f"{{{DFDL_NS}}}{local_name}")


def _local(tag: str) -> str:
    return etree.QName(tag).localname


def _walk_element(el, depth: int) -> tuple[DfdlField, int]:
    name = el.get("name", "")
    xsd_type = el.get("type", "")
    length_kind = _dfdl_attr(el, "lengthKind")
    length = _dfdl_attr(el, "length")
    separator = _dfdl_attr(el, "separator")
    encoding = _dfdl_attr(el, "encoding")

    node = DfdlField(
        name=name,
        xsd_type=xsd_type,
        length_kind=length_kind,
        length=length,
        separator=separator,
        encoding=encoding,
    )

    max_depth = depth
    for child in el.iter(f"{{{XSD_NS}}}element"):
        if child is el:
            continue
        # Only direct-ish descendants; full nesting handled recursively via complexType walk
    # Recurse into nested sequence/choice/complexType structures
    for ct in el.findall(f"{{{XSD_NS}}}complexType"):
        for seq in ct.findall(f"{{{XSD_NS}}}sequence") + ct.findall(f"{{{XSD_NS}}}choice"):
            for child_el in seq.findall(f"{{{XSD_NS}}}element"):
                child_node, child_depth = _walk_element(child_el, depth + 1)
                node.children.append(child_node)
                max_depth = max(max_depth, child_depth)

    return node, max_depth


def parse_dfdl(path: Path) -> DfdlSchemaAssessment:
    tree = etree.parse(str(path))
    root = tree.getroot()

    assessment = DfdlSchemaAssessment(
        schema_name=path.stem,
        source_file=str(path),
        format_kind="unknown",
    )

    top_fields = []
    max_depth = 0
    for el in root.findall(f"{{{XSD_NS}}}element"):
        node, depth = _walk_element(el, depth=1)
        top_fields.append(node)
        max_depth = max(max_depth, depth)

    assessment.fields = top_fields
    assessment.max_nesting_depth = max_depth

    # Infer overall format kind from the most common lengthKind seen.
    length_kinds = set()

    def collect(node: DfdlField):
        if node.length_kind:
            length_kinds.add(node.length_kind)
        for c in node.children:
            collect(c)

    for f in top_fields:
        collect(f)

    if "explicit" in length_kinds:
        assessment.format_kind = "fixed-width"
    elif "delimited" in length_kinds:
        assessment.format_kind = "delimited"
    elif any(k in length_kinds for k in ("implicit", "prefixed")):
        assessment.format_kind = "binary"
    else:
        assessment.format_kind = "unknown"

    _score(assessment)
    return assessment


def _score(a: DfdlSchemaAssessment) -> None:
    if a.format_kind in ("fixed-width", "delimited") and a.max_nesting_depth <= 2:
        a.tier = "green"
        a.rationale.append(
            f"{a.format_kind} format, shallow nesting (depth {a.max_nesting_depth}) — "
            f"maps cleanly to a Boomi Flat File Profile"
        )
    elif a.format_kind in ("fixed-width", "delimited") and a.max_nesting_depth > 2:
        a.tier = "amber"
        a.rationale.append(
            f"{a.format_kind} format but deep nesting (depth {a.max_nesting_depth}) — "
            f"verify Profile segment/group hierarchy carefully"
        )
    elif a.format_kind == "binary":
        a.tier = "amber"
        a.rationale.append(
            "Binary/copybook-derived format — verify encoding (EBCDIC/COMP-3 etc.) "
            "handling explicitly before generating the Profile"
        )
    else:
        a.tier = "red"
        a.rationale.append(
            "Could not confidently determine physical format (no recognized dfdl:lengthKind "
            "found) — manual Profile authoring required"
        )


def assessment_to_dict(a: DfdlSchemaAssessment) -> dict:
    return asdict(a)


def print_summary(a: DfdlSchemaAssessment) -> None:
    print(f"Schema: {a.schema_name}  [{a.format_kind}, tier: {a.tier}]")
    print(f"  Max nesting depth: {a.max_nesting_depth}")

    def show(node: DfdlField, indent: str):
        print(f"{indent}- {node.name} ({node.xsd_type})  lengthKind={node.length_kind} length={node.length}")
        for c in node.children:
            show(c, indent + "    ")

    for f in a.fields:
        show(f, "  ")
    for r in a.rationale:
        print(f"  - {r}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("xsd_path", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if not args.xsd_path.exists():
        print(f"File not found: {args.xsd_path}", file=sys.stderr)
        return 1

    assessment = parse_dfdl(args.xsd_path)

    if args.json:
        print(json.dumps(assessment_to_dict(assessment), indent=2))
    else:
        print_summary(assessment)
    return 0


if __name__ == "__main__":
    sys.exit(main())
