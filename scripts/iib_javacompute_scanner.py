"""
iib_javacompute_scanner.py — heuristically classify a JavaCompute node's Java source into
one of the migration categories from copilot-instructions.md:

  - pure_mapping        -> Boomi Map Shape
  - algorithm           -> Boomi Groovy Script Shape
  - data_processing      -> Boomi Data Process Shape
  - external_io          -> flag RED, recommend Custom Extension + architect review

This is a heuristic scanner, not a Java compiler front-end: it looks for import statements,
method calls, and structural signals rather than building an AST. It is intentionally
conservative — anything it can't confidently classify as pure_mapping or algorithm falls
through to external_io (RED) rather than being under-flagged.

Usage:
    python scripts/iib_javacompute_scanner.py path/to/MyJavaComputeNode.java
    python scripts/iib_javacompute_scanner.py path/to/MyJavaComputeNode.java --json
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Imports that signal external I/O / non-portable logic -> RED
EXTERNAL_IO_IMPORTS = [
    r"java\.sql\.",           # raw JDBC outside standard connector pattern
    r"java\.net\.",           # sockets/HTTP outside Boomi connectors
    r"javax\.jms\.",          # direct JMS API usage
    r"java\.util\.concurrent", # threading
    r"java\.lang\.reflect",   # reflection
    r"com\.ibm\.mq\.",        # direct MQ client API
    r"org\.apache\.http",     # raw HTTP client libraries
    r"javax\.crypto\.",       # custom crypto — needs review even if portable
]

# Method-body signals of pure field mapping (get/set on MbMessage / MbElement trees)
MAPPING_SIGNALS = [
    r"\.getRootElement\(\)",
    r"\.createElementAsLastChild\(",
    r"\.copyElementTree\(",
    r"MbElement\s+\w+\s*=",
    r"\.setValue\(",
]

# Signals of a self-contained algorithm (loops/conditionals/math over local data only)
ALGORITHM_SIGNALS = [
    r"\bfor\s*\(",
    r"\bwhile\s*\(",
    r"\bswitch\s*\(",
    r"Math\.",
    r"BigDecimal",
    r"\bif\s*\(",
]

IMPORT_PATTERN = re.compile(r"^\s*import\s+([\w.]+)\s*;", re.MULTILINE)
CLASS_PATTERN = re.compile(r"\bclass\s+(\w+)\b")


@dataclass
class JavaComputeAssessment:
    class_name: str
    source_file: str
    imports: list[str] = field(default_factory=list)
    external_io_hits: list[str] = field(default_factory=list)
    mapping_signal_count: int = 0
    algorithm_signal_count: int = 0
    classification: str = "external_io"
    boomi_target: str = ""
    tier: str = "red"
    rationale: list[str] = field(default_factory=list)


CLASSIFICATION_TO_BOOMI = {
    "pure_mapping": ("Map Shape", "green"),
    "algorithm": ("Groovy Script Shape", "amber"),
    "data_processing": ("Data Process Shape (custom scripting)", "amber"),
    "external_io": ("Custom Extension — architect to author, mandatory review", "red"),
}


def scan_java(path: Path) -> JavaComputeAssessment:
    source = path.read_text(encoding="utf-8", errors="replace")

    class_match = CLASS_PATTERN.search(source)
    class_name = class_match.group(1) if class_match else path.stem

    imports = IMPORT_PATTERN.findall(source)

    external_hits = []
    for pattern in EXTERNAL_IO_IMPORTS:
        for imp in imports:
            if re.search(pattern, imp):
                external_hits.append(imp)

    mapping_count = sum(len(re.findall(p, source)) for p in MAPPING_SIGNALS)
    algorithm_count = sum(len(re.findall(p, source)) for p in ALGORITHM_SIGNALS)

    assessment = JavaComputeAssessment(
        class_name=class_name,
        source_file=str(path),
        imports=imports,
        external_io_hits=external_hits,
        mapping_signal_count=mapping_count,
        algorithm_signal_count=algorithm_count,
    )

    _classify(assessment)
    return assessment


def _classify(a: JavaComputeAssessment) -> None:
    if a.external_io_hits:
        a.classification = "external_io"
        a.rationale.append(
            f"Imports outside standard connector pattern: {a.external_io_hits}"
        )
    elif a.mapping_signal_count > 0 and a.algorithm_signal_count == 0:
        a.classification = "pure_mapping"
        a.rationale.append(
            f"{a.mapping_signal_count} field-mapping signal(s), no algorithmic control flow"
        )
    elif a.algorithm_signal_count > 0 and a.mapping_signal_count == 0:
        a.classification = "algorithm"
        a.rationale.append(
            f"{a.algorithm_signal_count} algorithmic control-flow signal(s), "
            f"no direct tree mapping detected"
        )
    elif a.mapping_signal_count > 0 and a.algorithm_signal_count > 0:
        a.classification = "data_processing"
        a.rationale.append(
            f"Mixed signals — {a.mapping_signal_count} mapping, "
            f"{a.algorithm_signal_count} algorithmic; treat as custom Data Process, "
            f"consider splitting into a Map + Groovy Script during /plan"
        )
    else:
        a.classification = "external_io"
        a.rationale.append(
            "No recognizable mapping or algorithm signal found — cannot confidently "
            "classify; defaulting to manual review rather than under-flagging"
        )

    target, tier = CLASSIFICATION_TO_BOOMI[a.classification]
    a.boomi_target = target
    a.tier = tier


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("java_path", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if not args.java_path.exists():
        print(f"File not found: {args.java_path}", file=sys.stderr)
        return 1

    assessment = scan_java(args.java_path)

    if args.json:
        print(json.dumps(asdict(assessment), indent=2))
    else:
        print(f"Class: {assessment.class_name}")
        print(f"  Classification: {assessment.classification}  [tier: {assessment.tier}]")
        print(f"  Boomi target: {assessment.boomi_target}")
        for r in assessment.rationale:
            print(f"  - {r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
