"""
tdd_parser.py — TDD source: reads a Technical Design Document (TDD) and produces the
same common_ir.IntegrationIR as the migration parsers, so the existing /analyze →
/migration-plan → /migrate → /push → validate pipeline builds new Boomi processes from a
design instead of migrating legacy code.

Accepted inputs (in one subfolder of tdd-source/):
  *.md / *.txt            Markdown that follows templates/tdd-input-template.md parses best
  *.docx                  headings, lists and tables are read; "Integration: X" style lines work
                          even without Word heading styles
  *.pdf                   text via pdftotext (pypdf fallback); headings and column-aligned tables
                          are reconstructed best-effort
  *.xlsx / *.xlsm / *.csv DATA-MAPPING files the TDD refers to (source field -> target field ->
                          rule ...). Each sheet is assigned to an integration by sheet name or by
                          the file/sheet being mentioned in that integration's section; anything
                          that can't be assigned is flagged, never guessed. (.xls: save as .xlsx.)
Every ambiguity becomes an unresolved question (-> gap report -> placeholder).

Structure recognised:
  "Integration: <Name>"  (heading, any level)  -> one MAIN_<Name> Boomi process
  "Common: <Name>" / "Common Subprocess: <Name>" -> one Common_<Name> subprocess
  under each: Trigger line, "Process Flow"/"Steps" (numbered/bulleted), "Mappings" table,
              "Error Handling", "Test Scenarios"
  document-level tables: "Systems and Connections", "Data Contracts"
  a flow step can name a subprocess explicitly: [call: Common Audit]

Usage:
    python scripts/tdd_parser.py tdd-source/MyProject [--json]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import common_ir as ir_mod

TDD_MAP = {
    "trigger": ("trigger", "Start shape (listener / schedule / connector listen)", "connectivity", "green"),
    "map": ("map", "Boomi Map (one per input message)", "transformation", "green"),
    "connector": ("invoke", "Connector operation (HTTP Client preferred over REST Client)", "connectivity", "green"),
    "call": ("invoke", "Process Call to common subprocess", "orchestration", "green"),
    "decision": ("decision", "Decision or Route", "orchestration", "amber"),
    "loop": ("loop", "Document flow / Map looping / process loop", "orchestration", "amber"),
    "error": ("error", "Try/Catch and exception handling", "transactions", "amber"),
    "script": ("invoke", "Data Process / Groovy script — logic must be specified", "transformation", "amber"),
    "reply": ("load", "Return Documents / Response", "orchestration", "green"),
    "log": ("invoke", "Notify / Message shape (logging/audit)", "orchestration", "green"),
    "unknown": ("invoke", "Ambiguous step — BLOCKER until the TDD specifies it", "artifacts", "amber"),
}
STEP_RULES = [  # ordered; first match wins (after explicit [call: X])
    ("trigger", r"^(receive|accept|listen|on (a |each )?(schedule|timer|file|message|request)|triggered|poll)"),
    ("reply", r"^(return|respond|reply|send back)\b"),
    ("error", r"\b(on error|on failure|if .*(fail|error)|exception|retry|dead.?letter|alert|notify .*(failure|error))\b"),
    ("decision", r"^(if|when|else|otherwise|depending|route|branch|check whether|validate)\b|\bif\b.*\b(then|else|otherwise|invalid|valid)\b|\bbased on\b"),
    ("loop", r"\b(for each|foreach|each|iterate|loop over|per (line|item|record))\b"),
    ("map", r"\b(map|transform|convert|translate|enrich|format|build|compose|restructure)\b"),
    ("log", r"\b(log|audit|trace)\b"),
    ("script", r"\b(script|groovy|custom (code|logic|algorithm)|calculate|compute|algorithm)\b"),
    ("connector", r"\b(send|post|put|patch|get|fetch|read|write|query|select|insert|update|upsert|delete|publish|consume|call|invoke|lookup|look up|upload|download|store|save|create|retrieve)\b"),
]
TRIGGER_TYPES = {"api": "api", "rest": "api", "http": "api", "webhook": "webhook", "schedule": "schedule",
                 "scheduled": "schedule", "cron": "schedule", "timer": "schedule", "listener": "listener",
                 "queue": "listener", "jms": "listener", "kafka": "listener", "file": "file", "sftp": "file",
                 "manual": "manual", "event": "listener"}
HEAD = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


# ---------- input -> markdown-ish text ----------
def _docx_to_text(path: Path) -> str:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    W = "{%s}" % ns["w"]
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find("w:body", ns)
    out: list[str] = []
    for el in body:
        if el.tag == W + "p":
            text = "".join(t.text or "" for t in el.iter(W + "t")).strip()
            if not text:
                continue
            style = el.find("w:pPr/w:pStyle", ns)
            sid = (style.get(W + "val") if style is not None else "") or ""
            m = re.match(r"(?i)heading\s*(\d)", sid) or re.match(r"(?i)^h(\d)$", sid)
            if m:
                out.append("#" * int(m.group(1)) + " " + text)
            elif el.find("w:pPr/w:numPr", ns) is not None or re.match(r"(?i)list", sid):
                out.append(f"- {text}")
            else:
                out.append(text)
        elif el.tag == W + "tbl":
            rows = []
            for tr in el.iter(W + "tr"):
                cells = ["".join(t.text or "" for t in tc.iter(W + "t")).strip() for tc in tr.iter(W + "tc")]
                rows.append("| " + " | ".join(cells) + " |")
            if rows:
                ncol = rows[0].count("|") - 1
                rows.insert(1, "|" + "---|" * ncol)
                out.extend(rows)
        out.append("")
    return "\n".join(out)


SECTION_DOC = r"(overview|systems and connections|systems|connections|data contracts|common subprocesses|non-functional requirements|deployment|integrations)"
SECTION_INT = r"(process flow|steps|mappings?|data mapping|error handling|test scenarios|trigger)"


def _promote_headings(text: str, detect_tables: bool) -> str:
    """Rebuild markdown structure from plain text (PDF / unstyled Word / txt)."""
    out: list[str] = []
    tbl: list[list[str]] = []

    def flush():
        nonlocal tbl
        if len(tbl) >= 2 and len({len(r) for r in tbl}) == 1:
            out.append("| " + " | ".join(tbl[0]) + " |")
            out.append("|" + "---|" * len(tbl[0]))
            out.extend("| " + " | ".join(r) + " |" for r in tbl[1:])
        else:
            out.extend("   ".join(r) for r in tbl)
        tbl = []

    for line in text.splitlines():
        st = line.strip()
        if detect_tables and st:
            cols = re.split(r"\s{2,}", st)
            if len(cols) >= 2 and not re.match(r"^(\d+[.)]|[-*•])\s", st):
                tbl.append(cols)
                continue
        flush()
        if not st or st.startswith(("#", "|")):
            out.append(line)
        elif re.match(r"(?i)^(integration|common|shared|flow|api)\s*(sub)?(process)?\s*[:\-—]\s*\S", st):
            out.append("### " + st)
        elif re.fullmatch(rf"(?i)(\d+(\.\d+)*\.?\s*)?{SECTION_DOC}\s*:?", st):
            out.append("## " + st.rstrip(":"))
        elif re.fullmatch(rf"(?i)(\d+(\.\d+)*\.?\s*)?{SECTION_INT}\s*:?", st):
            out.append("#### " + st.rstrip(":"))
        else:
            out.append(line.replace("•", "-") if st.startswith("•") else line)
    flush()
    return "\n".join(out)


def _pdf_text(f: Path) -> str:
    try:
        r = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(f), "-"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    from pypdf import PdfReader  # fallback
    return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(f)).pages)


_CANON = [  # (canonical key, header regex)
    ("source field", r"source|^from|input"),
    ("target field", r"target|destination|^to$|output"),
    ("transformation / rule", r"transform|rule|logic|expression|derivation|mapping|function|formula"),
    ("default", r"default"),
    ("lookup", r"lookup|cross.?ref|reference"),
    ("condition", r"condition|when|filter"),
    ("source type", r"source.*type|from.*type"),
    ("target type", r"target.*type|to.*type"),
    ("required", r"required|mandatory|optional"),
]
SKIP_SHEETS = re.compile(r"(?i)^(cover|readme|read me|revision|history|change.?log|notes?|legend|instructions|toc|index)$")


def _rows_to_mapping(rows: list[list[str]]) -> list[dict]:
    """Find the header row (a row with a source-ish and a target-ish column) and normalise."""
    for hi, row in enumerate(rows[:20]):
        cells = [str(c or "").strip().lower() for c in row]
        src = next((i for i, c in enumerate(cells) if c and re.search(r"source|^from|input", c)), None)
        tgt = next((i for i, c in enumerate(cells) if c and re.search(r"target|destination|^to$|output", c) and i != src), None)
        if src is None or tgt is None:
            continue
        colmap: dict[int, str] = {}
        for i, c in enumerate(cells):
            if not c:
                continue
            for key, rx in _CANON:
                if key in colmap.values():
                    continue
                if re.search(rx, c) and not (key in ("source field", "target field") and re.search("type", c)):
                    colmap[i] = key
                    break
        colmap.setdefault(src, "source field"); colmap.setdefault(tgt, "target field")
        out = []
        for r in rows[hi + 1:]:
            d = {k: str(r[i]).strip() if i < len(r) and r[i] is not None else "" for i, k in colmap.items()}
            if any(d.values()):
                out.append(d)
        return out
    return []


def _read_mapping_file(f: Path, notes: list[str]) -> list[dict]:
    """Return [{'file','sheet','rows'}] for an Excel/CSV data-mapping file."""
    ext, found = f.suffix.lower(), []
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        for ws in wb.worksheets:
            if SKIP_SHEETS.match(ws.title.strip()):
                continue
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            m = _rows_to_mapping(rows)
            if m:
                found.append({"file": f.name, "sheet": ws.title, "rows": m})
            elif any(any(c not in (None, "") for c in r) for r in rows):
                notes.append(f"{f.name} / sheet '{ws.title}': no header row with Source and Target columns — not read as a data mapping.")
    elif ext == ".csv":
        import csv
        with f.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
            m = _rows_to_mapping([r for r in csv.reader(fh)])
        if m:
            found.append({"file": f.name, "sheet": f.stem, "rows": m})
        else:
            notes.append(f"{f.name}: no header row with Source and Target columns — not read as a data mapping.")
    return found


def read_tdd_text(folder: Path) -> tuple[str, list[str], list[str], list[dict]]:
    texts, files, notes, maptabs = [], [], [], []
    for f in sorted(folder.rglob("*")):
        if not f.is_file() or f.name.startswith(("~$", ".")):
            continue
        ext = f.suffix.lower()
        try:
            if ext in (".md", ".markdown"):
                texts.append(f.read_text(encoding="utf-8", errors="replace"))
            elif ext == ".txt":
                texts.append(_promote_headings(f.read_text(encoding="utf-8", errors="replace"), False))
            elif ext == ".docx":
                texts.append(_promote_headings(_docx_to_text(f), False))
            elif ext == ".pdf":
                texts.append(_promote_headings(_pdf_text(f), True))
                notes.append(f"{f.name}: PDF structure (headings/tables) was reconstructed from text layout — verify against the original; Markdown or DOCX is more reliable.")
            elif ext in (".xlsx", ".xlsm", ".csv"):
                maptabs += _read_mapping_file(f, notes)
            elif ext == ".xls":
                notes.append(f"{f.name}: legacy .xls is not read — save it as .xlsx and re-run.")
                continue
            else:
                continue
            files.append(str(f.relative_to(folder)))
        except Exception as e:  # noqa: BLE001
            notes.append(f"{f.name}: could not be read ({e}).")
    return "\n\n".join(texts), files, notes, maptabs


# ---------- markdown structure ----------
def _sections(text: str) -> list[dict]:
    secs, cur = [], {"level": 0, "title": "", "lines": []}
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        m = None if in_code else HEAD.match(line)
        if m:
            secs.append(cur)
            cur = {"level": len(m.group(1)), "title": re.sub(r"^\d+(\.\d+)*\.?\s*", "", m.group(2)).strip(), "lines": []}
        else:
            cur["lines"].append(line)
    secs.append(cur)
    return secs


def _table(lines: list[str]) -> list[dict]:
    rows = [l.strip() for l in lines if l.strip().startswith("|")]
    if len(rows) < 2:
        return []
    cells = lambda r: [c.strip() for c in r.strip().strip("|").split("|")]
    head = [h.lower() for h in cells(rows[0])]
    out = []
    for r in rows[1:]:
        c = cells(r)
        if all(re.fullmatch(r":?-{2,}:?", x or "--") for x in c):
            continue
        out.append({head[i] if i < len(head) else str(i): (c[i] if i < len(c) else "") for i in range(len(head))})
    return out


def _is_blank_val(v: str) -> bool:
    v = (v or "").strip()
    return (not v) or bool(re.fullmatch(r"\{\{.*\}\}|tbd|n/?a|-|\?", v, re.I))


def _steps_from(lines: list[str]) -> list[str]:
    steps: list[str] = []
    for l in lines:
        m = re.match(r"^(\s*)(?:\d+[.)]|[-*•])\s+(.*\S)", l)
        if not m:
            if l.strip() and steps and l.startswith((" ", "\t")):
                steps[-1] += " " + l.strip()
            continue
        if len(m.group(1)) >= 2 and steps:     # nested bullet = detail of the previous step
            steps[-1] += " — " + m.group(2)
        else:
            steps.append(m.group(2))
    return steps


def _kv(lines: list[str], key: str) -> str:
    for l in lines:
        m = re.match(rf"^\s*[-*]?\s*\**{key}\**\s*[:\-—]\s*(.+)$", l, re.I)
        if m:
            return m.group(1).strip()
    return ""


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", name.strip()).strip("_")


def _classify_step(text: str) -> str:
    t = text.strip().lower()
    for cat, rx in STEP_RULES:
        if re.search(rx, t):
            return cat
    return "unknown"


def parse_folder(folder: Path) -> ir_mod.IntegrationIR:
    if not folder.exists():
        raise FileNotFoundError(f"TDD folder not found: {folder}")
    ir = ir_mod.IntegrationIR(source_platform="tdd", source_id=folder.name, business_name=folder.name)
    text, files, notes, maptabs = read_tdd_text(folder)
    ir.unresolved_questions.extend(notes)
    if not text.strip() and not maptabs:
        ir.unresolved_questions.append("No readable TDD found (.md/.txt/.docx/.pdf). Add the Technical Design Document (and any .xlsx/.csv mapping files) to this folder.")
        ir_mod.score_dimension(ir, "artifacts", "red", "no TDD content")
        ir.complexity.rollup()
        return ir

    secs = _sections(text)
    integrations: dict[str, dict] = {}
    commons: dict[str, dict] = {}
    systems: list[dict] = []
    contracts: list[dict] = []
    current = None
    sub_kind = None
    for s in secs:
        title = s["title"]
        low = title.lower()
        m_int = re.match(r"(?i)^(integration|flow|api|interface)\s*[:\-—]\s*(.+)$", title)
        m_com = re.match(r"(?i)^(common|shared)(?:\s+(?:sub)?process)?\s*[:\-—]\s*(.+)$", title)
        if m_int:
            current = integrations.setdefault(m_int.group(2).strip(), {"lines": [], "sections": {}, "level": s["level"]})
            current["lines"] += s["lines"]; sub_kind = None; continue
        if m_com:
            current = commons.setdefault(m_com.group(2).strip(), {"lines": [], "sections": {}, "level": s["level"]})
            current["lines"] += s["lines"]; sub_kind = None; continue
        if current is not None and s["level"] > current["level"]:
            current["sections"].setdefault(low, []).extend(s["lines"])
            continue
        current = None
        if re.search(r"system|connection|endpoint", low):
            systems += _table(s["lines"])
        elif re.search(r"data contract|schema|message|payload|profile", low):
            contracts += _table(s["lines"])

    if not integrations:
        name = next((s["title"] for s in secs if s["level"] == 1 and s["title"]), folder.name)
        ir.unresolved_questions.append(
            "No 'Integration: <Name>' headings found — the whole document is treated as ONE integration "
            f"('{name}'). Use the TDD template headings to split multiple integrations.")
        body = [l for s in secs for l in ([f"## {s['title']}"] if s["title"] else []) + s["lines"]]
        sec_map: dict[str, list[str]] = {}
        for s in secs:
            sec_map.setdefault(s["title"].lower(), []).extend(s["lines"])
        integrations[name] = {"lines": body, "sections": sec_map, "level": 1}
        systems = systems or []
        for s in secs:
            if re.search(r"system|connection|endpoint", s["title"].lower()): systems += _table(s["lines"])
            elif re.search(r"data contract|schema|payload", s["title"].lower()): contracts += _table(s["lines"])

    # ---- connections & contracts
    sys_names = {}
    for row in systems:
        nm = row.get("name") or next(iter(row.values()), "")
        if _is_blank_val(nm):
            continue
        typ = (row.get("type") or "unspecified").lower()
        ep = next((v for k, v in row.items() if re.search(r"endpoint|url|host|notes", k) and not _is_blank_val(v)), None)
        auth = row.get("auth", "")
        sys_names[nm.lower()] = nm
        ir.connections.append(ir_mod.ConnectorOperation(
            logical_name=nm, connector=typ, endpoint=ep, operation=row.get("direction") or None,
            secret_ref="<PLACEHOLDER_CREDENTIAL>"))
        ir.unresolved_questions.append(
            f"Connection '{nm}' ({typ}): credentials{'' if _is_blank_val(auth) else ' (' + auth + ')'} are never taken from the TDD"
            f"{'; endpoint not specified' if ep is None else ''} — created with <PLACEHOLDER_*> values.")
    for row in contracts:
        nm = row.get("name") or next(iter(row.values()), "")
        if _is_blank_val(nm):
            continue
        fmt = (row.get("format") or "json").lower()
        ref = next((v for k, v in row.items() if re.search(r"schema|sample", k) and not _is_blank_val(v)), None)
        ir.contracts.append(ir_mod.DataContract(name=nm, format=fmt if fmt in ("json", "xml", "flat", "binary") else "json", schema_ref=ref))
        if ref is None:
            ir.unresolved_questions.append(f"Data contract '{nm}' has no schema/sample — BLOCKER: the profile cannot be built without the message structure.")
        elif re.search(r"\.(json|xsd|xml|csv|txt|yaml|yml|wsdl)$", ref.strip(), re.I) and not any(
                p.name.lower() == Path(ref.strip()).name.lower() for p in folder.rglob("*") if p.is_file()):
            ir.unresolved_questions.append(f"Data contract '{nm}' refers to schema/sample file '{ref.strip()}', which is not in the folder — "
                                           f"BLOCKER: add the file (the profile cannot be built without it).")
    if not ir.connections:
        ir.unresolved_questions.append("No 'Systems and Connections' table found — connector steps must name their systems; connection properties become placeholders.")
    if not ir.contracts:
        ir.unresolved_questions.append("No 'Data Contracts' table found — BLOCKER unless the mapping tables fully define both message structures (confirm at /migration-plan).")

    # ---- flows
    def read_flow(name: str, blk: dict, is_common: bool) -> dict:
        secs_ = blk["sections"]
        pick = lambda rx: next((v for k, v in secs_.items() if re.search(rx, k)), [])
        steps_txt = _steps_from(pick(r"process flow|steps|flow|sequence|logic") or [l for l in blk["lines"]])
        trig = _kv(blk["lines"] + pick(r"trigger"), "trigger") or " ".join(l.strip("-* ").strip() for l in pick(r"trigger") if l.strip())
        maps = _table(pick(r"mapping")) or _table(blk["lines"])
        err = [l.strip("-* ").strip() for l in pick(r"error") if l.strip()]
        tests = [l.strip("-* ").strip() for l in pick(r"test") if l.strip()]
        return {"name": name, "steps": steps_txt, "trigger": trig, "maps": maps, "error": err, "tests": tests, "common": is_common}

    flows = {n: read_flow(n, b, False) for n, b in integrations.items()}
    cflows = {n: read_flow(n, b, True) for n, b in commons.items()}

    def comp_name(n: str, common: bool) -> str:
        base = re.sub(r'(?i)^(common|shared)[\s_-]+', '', n) if common else n
        pas = "".join(w[:1].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", base)) or _safe(base)
        return f"Common_{pas}" if common else f"MAIN_{pas}"

    # ---- Excel/CSV data-mapping files: assign each sheet to an integration (never guess)
    def _block_text(b: dict) -> str:
        return ("\n".join(b["lines"]) + "\n" + "\n".join(l for v in b["sections"].values() for l in v)).lower()
    _norm = lambda x: re.sub(r"[^a-z0-9]", "", x.lower())
    all_blocks = {**integrations, **commons}
    unassigned_maps: list[dict] = []
    for mt in maptabs:
        names_ = list(flows) + list(cflows)
        sheet_n = _norm(mt["sheet"])
        cands = [n for n in names_ if sheet_n and _norm(n) and (_norm(n) in sheet_n or sheet_n in _norm(n))]
        target = cands[0] if len(cands) == 1 else None
        if target is None:
            refs = [n for n, b in all_blocks.items() if mt["sheet"].lower() in _block_text(b) or mt["file"].lower() in _block_text(b)]
            target = refs[0] if len(refs) == 1 else None
        if target is None and len(flows) == 1 and not cflows:
            target = next(iter(flows))
        if target is not None:
            (flows.get(target) or cflows[target])["maps"] += mt["rows"]
        else:
            unassigned_maps.append(mt)
            ir.unresolved_questions.append(
                f"Mapping sheet '{mt['sheet']}' in {mt['file']} could not be assigned to an integration (name/reference not unique) — "
                f"its {len(mt['rows'])} field mappings are kept under '(unassigned)' — BLOCKER until the plan assigns them (or name the sheet after the integration).")
    low_text = text.lower()
    present = {Path(f).name.lower() for f in files} | {m["file"].lower() for m in maptabs}
    ref_tokens = {m.group(1).split("/")[-1].lower() for m in re.finditer(r"([\w\-.()/]+\.(?:xlsx|xlsm|xls|csv))\b", text, re.I)}
    ref_tokens |= {m.group(1).split("/")[-1].lower() for m in re.finditer(r"[\"'`]([^\"'`\n]+\.(?:xlsx|xlsm|xls|csv))[\"'`]", text, re.I)}
    # a token is "present" when it is, or is the tail of, a file that is in the folder (names with spaces)
    ref_files = {t for t in ref_tokens if not any(pf == t or pf.endswith(t) for pf in present)}
    ref_files_present = {pf for pf in present if pf in low_text}
    for rf in sorted(ref_files):
        if rf not in present:
            ir.unresolved_questions.append(f"The TDD refers to mapping file '{rf}' but it is not in the folder — BLOCKER for the mappings that depend on it until it is added.")
    for mf in sorted({m["file"] for m in maptabs}):
        if mf.lower() not in ref_files_present and not any(mf.lower().endswith(t) for t in ref_tokens):
            ir.unresolved_questions.append(f"Mapping file '{mf}' is in the folder but not referenced by the TDD — used anyway; confirm it belongs to this design.")

    cnames = {n.lower(): n for n in cflows}
    svc_map: dict[str, str] = {}
    calls: dict[str, set[str]] = {}
    ext_calls: dict[str, set[str]] = {}
    worst = {d: "green" for d in ("orchestration", "transformation", "connectivity", "transactions", "artifacts", "testing")}
    reasons: dict[str, set[str]] = {d: set() for d in worst}
    def bump(dim, tier, why):
        if ir_mod.TIER_RANK[tier] > ir_mod.TIER_RANK[worst[dim]]:
            worst[dim] = tier; reasons[dim] = set()
        if tier == worst[dim] and tier != "green":
            reasons[dim].add(why)

    for is_common, group in ((False, flows), (True, cflows)):
        for name, fl in group.items():
            comp = comp_name(name, is_common)
            svc_map[name] = comp
            calls[name] = set()
            # trigger
            if not is_common:
                ttype = next((v for k, v in TRIGGER_TYPES.items() if re.search(rf"\b{k}\b", fl["trigger"].lower())), None)
                if ttype is None:
                    ir.unresolved_questions.append(f"[{name}] Trigger not specified in the TDD — BLOCKER: state the trigger (api / schedule / listener / file) and its details.")
                    ttype = "manual"
                if len(flows) == 1:
                    ir.trigger = ir_mod.Trigger(type=ttype, configuration={"detail": fl["trigger"]})
                fl["trigger_type"] = ttype
            if not fl["steps"]:
                ir.unresolved_questions.append(f"[{name}] No process flow steps found — BLOCKER: the integration is not built until the process flow is supplied.")
                bump("artifacts", "red", "flow without steps")
            for i, st in enumerate(fl["steps"]):
                mcall = re.search(r"\[\s*call\s*:\s*([^\]]+)\]", st, re.I)
                cat, called = None, None
                if mcall:
                    called = mcall.group(1).strip(); cat = "call"
                else:
                    cat = _classify_step(st)
                    for cn in cnames:
                        if is_common and cnames[cn] == name:
                            continue  # a common subprocess doesn't call itself
                        if re.search(rf"\b{re.escape(cn)}\b", st.lower()) and re.search(r"\b(call|invoke|use|run|execute|log|audit)\b", st.lower()):
                            called, cat = cnames[cn], "call"; break
                step_id = f"{name}#{i}:{cat.upper()}"
                ir_type, target, dim, tier = TDD_MAP[cat]
                cfg = {"tdd_step": st, "boomi_target": target, "source_service": name, "boomi_component": comp}
                if cat == "call":
                    key = cnames.get(called.lower()) if called else None
                    if key:
                        calls[name].add(key); cfg["calls_service"] = key; cfg["calls_component"] = comp_name(key, True)
                    else:
                        ext_calls.setdefault(called, set()).add(name); cfg["calls_service"] = called; cfg["calls_component"] = ""
                if cat == "connector":
                    hit = next((orig for low_, orig in sys_names.items() if re.search(rf"\b{re.escape(low_)}\b", st.lower())), None)
                    cfg["system"] = hit or ""
                    if hit is None:
                        ir.unresolved_questions.append(f"[{name}] Step {i+1} ('{st[:70]}') uses a connector but names no system from the Systems table — BLOCKER: name the source/target system.")
                        bump("connectivity", "amber", "step with unnamed system")
                if cat == "unknown":
                    ir.unresolved_questions.append(f"[{name}] Step {i+1} ('{st[:70]}') is ambiguous — BLOCKER: specify what this step does (system, operation, data) before it can be built.")
                if cat == "script":
                    ir.unresolved_questions.append(f"[{name}] Step {i+1} requires custom logic that the TDD does not specify — BLOCKER: define the algorithm/rules.")
                ir.steps.append(ir_mod.Step(id=step_id, type=ir_type, config=cfg, source_locator=f"TDD:{name}/step {i+1}"))
                ir_mod.merge_traceability(ir, source_ref=f"TDD:{name}/step {i+1}", ir_ref=step_id)
                bump(dim, tier, cat)
            # mappings
            seen_m = set()
            for row in fl["maps"]:
                src = row.get("source field") or row.get("source") or next(iter(row.values()), "")
                tgt = row.get("target field") or row.get("target") or ""
                rule = next((v for k, v in row.items() if re.search(r"transform|rule|logic", k)), "")
                if _is_blank_val(src) or _is_blank_val(tgt) or (src, tgt) in seen_m:
                    continue
                seen_m.add((src, tgt))
                ir.mappings.append(ir_mod.Mapping(
                    source=f"{name}.{src}", target=tgt,
                    functions=[] if _is_blank_val(rule) or rule.lower() == "copy" else [rule],
                    default=None if _is_blank_val(row.get("default", "")) else row["default"],
                    lookup=None if _is_blank_val(row.get("lookup", "")) else row["lookup"],
                    condition=None if _is_blank_val(row.get("condition", "")) else row["condition"]))
            if not is_common and not fl["maps"] and any(_classify_step(s) == "map" for s in fl["steps"]):
                ir.unresolved_questions.append(f"[{name}] Mapping steps exist but no field-level mapping table — BLOCKER: supply the field mapping (TDD table or Excel/CSV sheet).")
                bump("transformation", "amber", "no field-level mappings")
            # errors
            if fl["error"]:
                ir.errors.handler.extend(f"[{name}] {e}" for e in fl["error"])
                ir.errors.catch_scope = ir.errors.catch_scope or "process"
            else:
                ir.unresolved_questions.append(f"[{name}] No error-handling design in the TDD — the standard basic error handling pattern is applied by default.")
                bump("transactions", "amber", "error handling unspecified")
            if not is_common and not fl["tests"]:
                bump("testing", "amber", "no test scenarios")
                ir.unresolved_questions.append(f"[{name}] No test scenarios in the TDD — /unittest derives them from the flow.")

    for mt in unassigned_maps:
        for row in mt["rows"]:
            if not _is_blank_val(row.get("source field", "")) and not _is_blank_val(row.get("target field", "")):
                ir.mappings.append(ir_mod.Mapping(source=f"(unassigned).{row['source field']}", target=row["target field"],
                                                   functions=[] if _is_blank_val(row.get("transformation / rule", "")) else [row["transformation / rule"]]))

    # ---- consolidation (same shape as webMethods/TIBCO so prompts and verifier work unchanged)
    users: dict[str, set[str]] = {c: set() for c in cflows}
    for caller, cs in calls.items():
        for c in cs:
            users[c].add(caller)
    def used_by_integrations(c: str, seen=None) -> set[str]:
        seen = seen or set()
        out = set()
        for u in users.get(c, ()):
            if u in seen: continue
            seen.add(u)
            out |= {u} if u in flows else used_by_integrations(u, seen)
        return out
    integ_out = []
    for n in flows:
        direct = sorted(comp_name(c, True) for c in calls[n])
        integ_out.append({"process": comp_name(n, False), "entry_service": n, "kind": "integration",
                          "trigger": flows[n].get("trigger_type", ""), "trigger_detail": flows[n].get("trigger", ""), "is_listener": flows[n].get("trigger_type") in ("api", "webhook", "listener"),
                          "inlined_services": [], "calls_shared": direct, "source_flow_count": 1})
    shared_out = []
    for c in cflows:
        shared_out.append({"process": comp_name(c, True), "service": c, "folded_services": [],
                           "used_by": sorted(comp_name(u, u in cflows) for u in users[c]),
                           "calls_shared": sorted(comp_name(x, True) for x in calls[c]), "recursive": False})
        if not users[c]:
            ir.unresolved_questions.append(f"Common subprocess '{c}' is not called by any integration — built anyway; confirm it is needed.")
    order, done, pending = [], set(), {x["process"]: x for x in shared_out}
    while pending:
        nm = next((k for k, x in sorted(pending.items()) if all(d in done or d not in pending for d in x["calls_shared"])), sorted(pending)[0])
        order.append(nm); done.add(nm); del pending[nm]
    order += [i["process"] for i in integ_out]
    ir.consolidation = {
        "rule": "TDD: one MAIN_ process per integration in the TDD; common subprocesses as designed",
        "entry_points": list(flows), "integrations": integ_out, "shared_subprocesses": shared_out,
        "service_to_component": svc_map, "generation_order": order, "recursive_services": [],
        "unreachable_cycles": [], "external_invokes": {k: sorted(v) for k, v in ext_calls.items()},
        "tdd_files": files,
        "mapping_files": sorted({m["file"] for m in maptabs}),
    }
    for ext, who in ext_calls.items():
        ir.unresolved_questions.append(f"Call to '{ext}' (from {', '.join(sorted(who))}) is not defined as a Common subprocess in the TDD — BLOCKER: define it (or give the component ID of an existing Boomi process).")

    for dim, tier in worst.items():
        ir_mod.score_dimension(ir, dim, tier, ", ".join(sorted(reasons[dim])) or "specified in TDD")
    ir.complexity.rollup()
    return ir


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        ir = parse_folder(a.folder)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr); return 1
    if a.json:
        print(json.dumps(ir.to_dict(), indent=2)); return 0
    c = ir.consolidation
    print(f"TDD: {ir.source_id}  [{ir.complexity.tier.upper()}]")
    print(f"  Steps: {len(ir.steps)}  Mappings: {len(ir.mappings)}  Connections: {len(ir.connections)}  Contracts: {len(ir.contracts)}")
    for dim, v in ir.complexity.dimensions.items():
        print(f"  {dim}: {v['tier']} — {v['reason']}")
    for i in c.get("integrations", []):
        print(f"    PROCESS {i['process']} [{i['trigger']}] calls: {', '.join(i['calls_shared']) or '-'}")
    for sp in c.get("shared_subprocesses", []):
        print(f"    SUBPROCESS {sp['process']} used by {', '.join(sp['used_by']) or '-'}")
    for q in ir.unresolved_questions:
        print(f"  ! {q}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
