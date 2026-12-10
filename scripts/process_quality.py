"""
process_quality.py — production-grade structural checks on generated Boomi process XML.

Run on every process BEFORE it is pushed (/migrate) and again in migration_validator. It
checks what a senior Boomi reviewer checks first; it is not a substitute for a test run.

ERRORS (process must not be pushed):
  - XML not well-formed / no shapes
  - no Try/Catch (catcherrors) or its Catch path not wired
  - catch path does not reach the error handler slot (MAIN_/listener) or an Exception
    shape / error handler (Common_ subprocesses must propagate or handle)
  - MAIN_ process missing an AUDIT START / AUDIT END / AUDIT ERROR slot
  - handler slot not built per the frozen handlers.json (Process Route with the configured
    resource::rout:<id> + route key, or a [PLACEHOLDER] Notify when the project has none)
  - any Process Route reference without the resource::rout: prefix
  - Stop shape without the `continue` attribute
  - unwired outbound path (toShape missing / "unset")
  - skeleton process: no business shapes (map / connector / decision / process call / ...)
  - "NOT IMPLEMENTED" / "TODO" / "<PLACEHOLDER_PROCESS_LOGIC>" text in the process
  - role "placeholder" (PLACEHOLDER_<Subject>_<gap>): only accepted when the architect requested
    it with MODIFY PLAN (readiness.json placeholder_processes); it must carry the
    [PLACEHOLDER-PROCESS] Notify and keep Try/Catch with a re-throw. Never a way around the
    no-skeleton rule for anything else.
  - unresolved {{component:...}} token is fine before push; a hard-coded secret is not
WARNINGS:
  - [PLACEHOLDER] handler Notify shapes present (tracked for replacement)
  - Notify shapes that log the full document (valueType="current") — audit is metadata-only

Usage:
  python scripts/process_quality.py --flow-name N --file processes/MAIN_X.xml --role main
  python scripts/process_quality.py --flow-name N --file processes/PLACEHOLDER_X_G1a2b3c.xml --role placeholder
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import re
import sys
from pathlib import Path

from lxml import etree

import boomi_common as common
import handler_config

NON_BUSINESS = {"start", "stop", "notify", "catcherrors", "branch", "processroute", "documentproperties",
                "exception", "returndocuments", "flowcontrol", "message"}
SECRET_ATTR = re.compile(r"^(password|passwd|pwd|secret|clientsecret|client_secret|apikey|api_key|accesstoken|token|privatekey)$", re.I)
FORBIDDEN_TEXT = re.compile(r"NOT IMPLEMENTED|\bTODO\b|<PLACEHOLDER_PROCESS_LOGIC>|&lt;PLACEHOLDER_PROCESS_LOGIC&gt;", re.I)


def _local(e) -> str:
    return etree.QName(e).localname if isinstance(e.tag, str) else ""


def _shapes(root) -> dict[str, etree._Element]:
    return {s.get("name"): s for s in root.iter() if _local(s) == "shape" and s.get("name")}


def _targets(shape) -> list[tuple[str, str]]:
    """[(dragpoint identifier/text, toShape)]"""
    out = []
    for dp in shape.iter():
        if _local(dp) == "dragpoint":
            out.append((dp.get("identifier") or dp.get("text") or "", dp.get("toShape") or ""))
    return out


def _reach(shapes: dict, start: str) -> set[str]:
    seen, stack = set(), [start]
    while stack:
        n = stack.pop()
        if n in seen or n not in shapes:
            continue
        seen.add(n)
        stack.extend(t for _, t in _targets(shapes[n]) if t and t != "unset")
    return seen


def _label(s) -> str:
    return (s.get("userlabel") or "").strip()


def check_xml(xml_text: str, role: str, hc: handler_config.HandlerConfig | None, is_listener: bool = False) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        root = etree.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    except etree.XMLSyntaxError as e:
        return [f"XML is not well-formed: {e}"], []
    shapes = _shapes(root)
    if not shapes:
        return ["no shapes found — not a process"], []

    types = {n: s.get("shapetype", "") for n, s in shapes.items()}

    # Unwired paths and Stop correctness
    for n, s in shapes.items():
        t = types[n]
        for ident, to in _targets(s):
            if not to or to == "unset":
                errors.append(f"{n} ({t}{' ' + _label(s) if _label(s) else ''}): outbound path '{ident or 'out'}' is not wired")
        if t == "stop":
            stop = next((e for e in s.iter() if _local(e) == "stop"), None)
            if stop is None or stop.get("continue") is None:
                errors.append(f"{n}: Stop shape without the 'continue' attribute (runtime NullPointerException)")
        if t == "processroute":
            prc = next((e for e in s.iter() if _local(e) == "processroutecall"), None)
            rid = prc.get("processRouteId", "") if prc is not None else ""
            if not rid.startswith("resource::rout:"):
                errors.append(f"{n}: Process Route reference '{rid}' lacks the resource::rout: prefix (fails only at execution)")

    # Try/Catch
    catches = [n for n, t in types.items() if t == "catcherrors"]
    if not catches:
        errors.append("no Try/Catch shape — basic error handling is mandatory on every process")
    catch_paths: set[str] = set()
    for c in catches:
        err_to = [to for ident, to in _targets(shapes[c]) if ident == "error"]
        if not err_to or not err_to[0] or err_to[0] == "unset":
            errors.append(f"{c}: Try/Catch Catch path is not wired")
        else:
            catch_paths |= _reach(shapes, err_to[0])

    def slot(label: str) -> list[str]:
        return [n for n, s in shapes.items() if label in _label(s).upper()]

    def check_slot(label: str, h: handler_config.HandlerSpec | None, key_event: str):
        found = slot(label)
        if not found:
            return False
        if h is None:
            return True
        for n in found:
            s = shapes[n]
            if h.mode == "process_route":
                if types[n] == "documentproperties":
                    continue
                if types[n] != "processroute":
                    errors.append(f"{n} ({label}): expected a Process Route call to the common {h.kind} handler, found {types[n]}")
                    continue
                prc = next(e for e in s.iter() if _local(e) == "processroutecall")
                if prc.get("processRouteId") != f"resource::rout:{h.process_route_id}":
                    errors.append(f"{n} ({label}): Process Route id {prc.get('processRouteId')} ≠ configured {h.kind} handler")
                rp = next((e for e in s.iter() if _local(e) == "routeParameter"), None)
                sp = next((e for e in rp.iter() if _local(e) == "staticparameter"), None) if rp is not None else None
                if sp is None or sp.get("staticproperty") != h.route_keys.get(key_event):
                    errors.append(f"{n} ({label}): route key ≠ configured key '{h.route_keys.get(key_event)}'")
            elif h.mode == "placeholder":
                if types[n] == "notify" and handler_config.PLACEHOLDER_TAG in _label(s):
                    warnings.append(f"{n}: {label} is a placeholder Notify — replace with the common {h.kind} handler when available")
                elif types[n] != "stop":
                    errors.append(f"{n} ({label}): project has no {h.kind} handler — expected a {handler_config.PLACEHOLDER_TAG} Notify, found {types[n]}")
        return True

    audit = hc.audit if hc else None
    err_h = hc.error if hc else None
    if role == "main":
        for ev in ("START", "END", "ERROR"):
            if not check_slot(handler_config.LABEL[ev], audit, ev):
                errors.append(f"missing {handler_config.LABEL[ev]} slot (audit at start, end and error is mandatory)")
        if not check_slot(handler_config.LABEL["HANDLER"], err_h, "ERROR"):
            errors.append("missing ERROR HANDLER slot on the catch path")
        for ev in ("ERROR",):
            if catch_paths and not set(slot(handler_config.LABEL[ev])) & catch_paths:
                errors.append(f"{handler_config.LABEL[ev]} is not on the Try/Catch catch path")
        if catch_paths and not set(slot(handler_config.LABEL["HANDLER"])) & catch_paths:
            errors.append("ERROR HANDLER is not on the Try/Catch catch path")
    elif role == "listener":
        if catch_paths and not ({n for n in catch_paths if types[n] in ("returndocuments", "exception")} or set(slot("ERROR HANDLER")) & catch_paths):
            errors.append("listener catch path must return an error response (Return Documents) or raise an Exception")
        if not any(t == "processcall" for t in types.values()):
            errors.append("listener must delegate to its MAIN_ process via a Process Call (thin listener architecture)")
    elif role == "placeholder":
        tagged = [n for n, s in shapes.items() if types[n] == "notify" and "[PLACEHOLDER-PROCESS]" in _label(s)]
        if not tagged:
            errors.append("placeholder process without its [PLACEHOLDER-PROCESS] Notify — it must be unmistakable")
        if catch_paths and not {n for n in catch_paths if types[n] == "exception"}:
            errors.append("placeholder process catch path must re-throw (Exception shape) to the caller")
        warnings.append("placeholder process (architect override): stands in for missing logic — replace before PROD")
    elif role == "common":
        if catch_paths and not ({n for n in catch_paths if types[n] == "exception"} or set(slot("ERROR HANDLER")) & catch_paths):
            errors.append("Common_ subprocess catch path must re-throw (Exception shape) to the caller or call the ERROR HANDLER")

    # Skeleton detection
    business = [n for n, t in types.items() if t not in NON_BUSINESS]
    if role not in ("listener", "placeholder") and not business:
        errors.append("skeleton process: no business shapes (map/connector/decision/process call/...) — not built per the no-skeleton rule")

    text = xml_text if isinstance(xml_text, str) else xml_text.decode("utf-8", "replace")
    if FORBIDDEN_TEXT.search(text):
        errors.append("contains NOT IMPLEMENTED / TODO / PROCESS_LOGIC placeholder text — incomplete logic must be a reported gap, not a build")

    for e in root.iter():
        if not isinstance(e.tag, str):
            continue
        for k, v in e.attrib.items():
            if SECRET_ATTR.match(k) and v and not v.startswith("<PLACEHOLDER_") and v not in ("true", "false"):
                errors.append(f"hard-coded secret in attribute '{k}' — use a placeholder / environment extension")

    for n, s in shapes.items():
        if types[n] == "notify" and any(_local(e) == "parametervalue" and e.get("valueType") == "current" for e in s.iter()):
            warnings.append(f"{n}: Notify logs the full document — audit/logging must be metadata-only")
    return errors, warnings


def check_file(flow_name: str, local_file: str, role: str, is_listener: bool = False) -> tuple[list[str], list[str]]:
    path = common.flow_output_dir(flow_name, ensure=False) / local_file
    if not path.exists():
        return [f"local file {local_file} not found"], []
    try:
        hc = handler_config.load(flow_name)
    except FileNotFoundError as e:
        return [str(e)], []
    errs, warns = check_xml(path.read_text(encoding="utf-8"), role, hc, is_listener)
    if role == "placeholder":
        import placeholder_process
        requested = {p["process"] for p in placeholder_process.for_folder(flow_name)}
        if path.stem not in requested:
            errs.append(f"{path.stem} is not a placeholder process requested with MODIFY PLAN for this folder "
                        f"(readiness.json placeholder_processes) — missing logic is otherwise a BLOCKER, never a stub")
    return errs, warns


def role_for(name: str, entry: dict) -> str:
    if entry.get("role"):
        return entry["role"]
    if name.startswith("PLACEHOLDER_"):
        return "placeholder"
    if entry.get("is_listener"):
        return "listener"
    return "main" if name.startswith("MAIN_") else "common"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--flow-name", required=True)
    ap.add_argument("--file", required=True, help="path relative to migration-output/<flow>/")
    ap.add_argument("--role", choices=["main", "common", "listener", "placeholder"], required=True)
    a = ap.parse_args()
    errs, warns = check_file(a.flow_name, a.file, a.role)
    for w in warns:
        print(f"  WARN  {w}")
    for e in errs:
        print(f"  ERROR {e}")
    print("PASS" if not errs else "FAIL")
    return 0 if not errs else 1


if __name__ == "__main__":
    sys.exit(main())
