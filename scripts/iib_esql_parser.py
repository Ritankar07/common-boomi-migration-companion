"""
iib_esql_parser.py — parse an IIB/ACE .esql module into structured logic units for the
scoring pipeline and for /plan's ESQL-translation section.

ESQL is a declarative SQL-like language, not XML, so this is a line-oriented / regex-based
parser rather than a formal grammar parser. It is deliberately conservative: it counts and
extracts statement categories accurately enough to drive complexity scoring and blueprint
pseudocode, but it does not attempt full semantic analysis of arbitrary expressions.

Usage:
    python scripts/iib_esql_parser.py path/to/Module.esql
    python scripts/iib_esql_parser.py path/to/Module.esql --json
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

# Strip ESQL block comments (/* ... */) and line comments (-- ...) before scanning.
BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
LINE_COMMENT = re.compile(r"--.*?$", re.MULTILINE)

MODULE_PATTERN = re.compile(r"CREATE\s+(COMPUTE|FILTER|DATABASE)\s+MODULE\s+([\w.]+)", re.IGNORECASE)

STATEMENT_PATTERNS = {
    "SET": re.compile(r"^\s*SET\s+.+?;", re.IGNORECASE | re.MULTILINE | re.DOTALL),
    "IF_CASE": re.compile(r"^\s*(IF|CASE)\b", re.IGNORECASE | re.MULTILINE),
    "FOR": re.compile(r"^\s*FOR\s+\w+\s+AS\s+\w+\s+IN\s+", re.IGNORECASE | re.MULTILINE),
    "WHILE": re.compile(r"^\s*WHILE\b", re.IGNORECASE | re.MULTILINE),
    "THROW": re.compile(r"^\s*THROW\s+(USER\s+EXCEPTION|EXCEPTION)", re.IGNORECASE | re.MULTILINE),
    "CALL": re.compile(r"^\s*CALL\s+(\w+(?:\.\w+)*)\s*\(", re.IGNORECASE | re.MULTILINE),
    "CREATE_FIELD": re.compile(r"^\s*CREATE\s+FIELD\s+", re.IGNORECASE | re.MULTILINE),
    "DECLARE": re.compile(r"^\s*DECLARE\s+\w+", re.IGNORECASE | re.MULTILINE),
    "PROPAGATE": re.compile(r"^\s*PROPAGATE\b", re.IGNORECASE | re.MULTILINE),
    "PASSTHRU": re.compile(r"\bPASSTHRU\s*\(", re.IGNORECASE),
}

# Statement category -> (Boomi target construct, difficulty tier)
STATEMENT_TO_BOOMI = {
    "SET": ("Map field-to-field / formula function", "green"),
    "IF_CASE": ("Decision Shape", "amber"),
    "FOR": ("Map looping function", "amber"),
    "WHILE": ("Data Process Shape (Groovy) — no native Boomi WHILE primitive", "red"),
    "THROW": ("Exception connector + Try/Catch Shape", "amber"),
    "CALL": ("Sub-process invocation", "amber"),
    "CREATE_FIELD": ("New target field in Map", "green"),
    "DECLARE": ("Process/Document property", "green"),
    "PROPAGATE": ("Process flow continuation (structural)", "green"),
    "PASSTHRU": ("Database connector — raw SQL passthrough", "green"),
}


@dataclass
class EsqlModule:
    module_name: str
    module_type: str
    source_file: str
    statement_counts: dict[str, int] = field(default_factory=dict)
    call_targets: list[str] = field(default_factory=list)
    tier: str = "green"
    tier_reasons: list[str] = field(default_factory=list)
    # Logic detail for the plan (field-level, not just counts)
    set_mappings: list[dict] = field(default_factory=list)     # {target, source, kind, expr, loop}
    conditions: list[str] = field(default_factory=list)
    db_operations: list[dict] = field(default_factory=list)    # {op, table}
    propagates: list[str] = field(default_factory=list)        # TERMINAL 'out1' / LABEL 'X'
    throws: list[str] = field(default_factory=list)
    external_properties: list[str] = field(default_factory=list)  # DECLARE x EXTERNAL -> process property
    procedures: list[str] = field(default_factory=list)        # CREATE FUNCTION/PROCEDURE in this module
    java_procedures: list[str] = field(default_factory=list)   # LANGUAGE JAVA EXTERNAL NAME
    uses_environment: bool = False


def _strip_comments(text: str) -> str:
    text = BLOCK_COMMENT.sub("", text)
    text = LINE_COMMENT.sub("", text)
    return text


def parse_esql(path: Path) -> list[EsqlModule]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    text = _strip_comments(raw)

    modules: list[EsqlModule] = []
    module_matches = list(MODULE_PATTERN.finditer(text))

    if not module_matches:
        # Fall back to treating the whole file as one anonymous module.
        module_matches = [None]

    for idx, m in enumerate(module_matches):
        if m is None:
            module_type, module_name = "COMPUTE", path.stem
            body = text
        else:
            module_type, module_name = m.group(1).upper(), m.group(2)
            start = m.end()
            end = module_matches[idx + 1].start() if idx + 1 < len(module_matches) else len(text)
            body = text[start:end]

        counts = {}
        call_targets = []
        for category, pattern in STATEMENT_PATTERNS.items():
            matches = pattern.findall(body)
            counts[category] = len(matches)
            if category == "CALL":
                call_targets = [t if isinstance(t, str) else t[0] for t in matches]

        mod = EsqlModule(
            module_name=module_name,
            module_type=module_type,
            source_file=str(path),
            statement_counts=counts,
            call_targets=call_targets,
        )
        _extract_logic(mod, body)
        _score_module(mod)
        modules.append(mod)

    return modules


DOMAIN_PREFIX = re.compile(r"^(Output|Input)Root\.(XMLNSC|XMLNS|XML|JSON\.Data|JSON|DFDL|MRM|BLOB|SOAP\.Body|MIME)\.?", re.I)
SET_RX = re.compile(r"^\s*SET\s+([^=;]+?)\s*=\s*(.+?);", re.I | re.M | re.S)
REF_RX = re.compile(r"DECLARE\s+(\w+)\s+REFERENCE\s+TO\s+([\w.\[\]*{}'\"]+)", re.I)
FOR_RX = re.compile(r"^\s*FOR\s+(\w+)\s+AS\s+([\w.\[\]*{}'\"]+?)\s+DO\b(.*?)\bEND\s+FOR\s*;", re.I | re.M | re.S)
DB_RX = re.compile(r"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM|FROM)\s+Database\.([\w.{}]+)", re.I)


def norm_path(p: str) -> str:
    """OutputRoot.XMLNSC.Order.Id -> Order/Id ; InputRoot.JSON.Data.lines.Item[] -> lines/Item[]"""
    p = p.strip()
    p = DOMAIN_PREFIX.sub("", p)
    p = re.sub(r"\[\s*>?\s*\]|\[\s*<\s*\]", "[]", p)
    return p.replace(".", "/")


def _extract_logic(mod: EsqlModule, body: str) -> None:
    aliases = {a: t for a, t in REF_RX.findall(body)}
    loops = [(m.start(), m.end(), m.group(1), m.group(2)) for m in FOR_RX.finditer(body)]
    for a, t in [(l[2], l[3]) for l in loops]:
        aliases.setdefault(a, t)

    def resolve(expr: str) -> str:
        head = expr.split(".", 1)[0]
        if head in aliases:
            rest = expr[len(head):]
            return resolve(aliases[head]) + rest if aliases[head].split(".", 1)[0] != head else aliases[head] + rest
        return expr

    for m in SET_RX.finditer(body):
        tgt, src = " ".join(m.group(1).split()), " ".join(m.group(2).split())
        loop = next((l[3] for l in loops if l[0] <= m.start() < l[1]), "")
        rsrc = resolve(src)
        if re.fullmatch(r"(?i)CURRENT_(TIMESTAMP|DATE|TIME|GMTTIMESTAMP|GMTDATE|GMTTIME)|UUIDASCHAR|UUIDASBLOB", src):
            kind = "function"
        elif re.fullmatch(r"[\w.\[\]{}*'\"]+", src) and not re.fullmatch(r"'.*'|-?\d+(\.\d+)?|TRUE|FALSE|NULL", src, re.I):
            kind = "copy-all" if re.fullmatch(r"(?i)OutputRoot", tgt) else "copy"
        elif re.fullmatch(r"'.*'|-?\d+(\.\d+)?|TRUE|FALSE", src, re.I):
            kind = "constant"
        elif re.search(r"\w+\s*\(", src):
            kind = "function"
        else:
            kind = "expression"
        mod.set_mappings.append({
            "target": norm_path(resolve(tgt)), "source": norm_path(rsrc) if kind in ("copy", "copy-all") else src[:200],
            "kind": kind, "loop": norm_path(resolve(loop)) if loop else "",
            "raw_target": tgt[:120],
        })
    mod.conditions = [" ".join(c.split())[:160] for c in re.findall(r"\b(?:IF|ELSEIF|WHEN)\s+(.+?)\s+THEN\b", body, re.I | re.S)]
    mod.db_operations = [{"op": op.split()[0].upper() if op.upper() != "FROM" else "SELECT", "table": t} for op, t in DB_RX.findall(body)]
    mod.db_operations += [{"op": "PASSTHRU", "table": (re.search(r"(?i)\b(?:FROM|INTO|UPDATE)\s+([\w.]+)", q) or re.match(".*", "")).group(0)[:60]}
                          for q in re.findall(r"PASSTHRU\s*\(\s*'([^']{0,300})", body, re.I)]
    mod.propagates = [f"{k.upper()} {v}" for k, v in re.findall(r"PROPAGATE\s+TO\s+(TERMINAL|LABEL)\s+'([^']+)'", body, re.I)]
    mod.throws = [" ".join(t.split())[:160] for t in re.findall(r"THROW\s+USER\s+EXCEPTION([^;]*);", body, re.I | re.S)]
    mod.external_properties = re.findall(r"DECLARE\s+(\w+)\s+EXTERNAL\b", body, re.I)
    mod.procedures = re.findall(r"CREATE\s+(?:FUNCTION|PROCEDURE)\s+(\w+)", body, re.I)
    mod.java_procedures = re.findall(r"CREATE\s+(?:FUNCTION|PROCEDURE)\s+(\w+)[^;]*?LANGUAGE\s+JAVA", body, re.I | re.S)
    mod.uses_environment = bool(re.search(r"\bEnvironment\.", body))


def _score_module(mod: EsqlModule) -> None:
    """Apply the ESQL-only slice of the GREEN/AMBER/RED rubric (msgflow/Java/DFDL layers
    are combined separately by iib_scorer.py)."""
    tier_rank = {"green": 0, "amber": 1, "red": 2}
    worst = "green"
    reasons = []
    for category, count in mod.statement_counts.items():
        if count == 0:
            continue
        target, tier = STATEMENT_TO_BOOMI.get(category, ("Unknown", "red"))
        if tier_rank[tier] > tier_rank[worst]:
            worst = tier
        if tier != "green":
            reasons.append(f"{count}x {category} -> {target} [{tier}]")
    mod.tier = worst
    mod.tier_reasons = reasons


def modules_to_dict(modules: list[EsqlModule]) -> list[dict]:
    return [asdict(m) for m in modules]


def print_summary(modules: list[EsqlModule]) -> None:
    for mod in modules:
        print(f"Module: {mod.module_name} ({mod.module_type})  [tier: {mod.tier}]")
        for category, count in mod.statement_counts.items():
            if count:
                target, tier = STATEMENT_TO_BOOMI[category]
                print(f"    {category}: {count}  -> {target} [{tier}]")
        if mod.call_targets:
            print(f"    CALL targets: {mod.call_targets}")
        if mod.tier_reasons:
            print(f"    Tier reasons: {mod.tier_reasons}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("esql_path", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if not args.esql_path.exists():
        print(f"File not found: {args.esql_path}", file=sys.stderr)
        return 1

    modules = parse_esql(args.esql_path)

    if args.json:
        print(json.dumps(modules_to_dict(modules), indent=2))
    else:
        print_summary(modules)
    return 0


if __name__ == "__main__":
    sys.exit(main())
