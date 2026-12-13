"""
coverage_verifier.py — proves the redesigned Boomi solution has not missed anything that
exists in the source flow(s).

Flow:
  1. /analyze saves the parsed IR:      source-ir.json   (MigrationPlan/ folder)
  2. `init` builds the list of every source item that must be accounted for (every step,
     mapping, connection, data contract and — for webMethods — every flow service) and writes
     a skeleton coverage.json with each item "unmapped".
  3. /migration-plan fills coverage.json: for each source item, WHERE it lives in the Boomi
     design (component + shape) or WHY it is intentionally merged / native / dropped.
  4. `check` verifies nothing is missing, unmapped, or unexplained. It GATES /migration-plan
     (stage "plan": must pass before APPROVE PLAN). After approval, /migrate only REPORTS
     (stage "built": issues are warnings, never sent back to the plan).
  `gaps` delegates to build_readiness.py: writes readiness.json + gap-report.md (BLOCKER /
     REVIEW / PLACEHOLDER / INFO per gap, BUILDABLE / REVIEW / BLOCKED per component).

Dispositions:
  mapped       -> implemented as its own shape/step            (needs boomi_component)
  merged       -> redesigned: folded into another shape        (needs boomi_component + reason)
  native       -> handled natively by Boomi (e.g. retry, msg)  (needs boomi_component + reason)
  placeholder  -> ONLY for connection items (conn:*): built with <PLACEHOLDER_*> values
                  (needs boomi_component + reason). Process logic is never a placeholder.
  blocked      -> belongs to a component build_readiness marks BLOCKED (most of its logic is
                  unknown, or kept blocking); not built (needs reason = the gap id(s))
  stand-in     -> source logic built as a placeholder process (automatically under C22, or
                  MODIFY PLAN: <gap> placeholder): boomi_component = the PLACEHOLDER_<...>_<gap>
                  process from readiness.json, reason = the gap id
  dropped      -> intentionally not migrated                   (needs reason)

Every integration's main process must be named MAIN_<Name>.

Usage:
  python scripts/coverage_verifier.py init  --flow-name N [--ir-json file.json]
  python scripts/coverage_verifier.py gaps  --flow-name N
  python scripts/coverage_verifier.py check --flow-name N [--stage plan|built]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import sys
from pathlib import Path

import boomi_common as common
import common_ir as ir_mod

MAIN_PREFIX = "MAIN_"
DISPOSITIONS = {"mapped", "merged", "native", "placeholder", "blocked", "dropped", "stand-in"}
NEEDS_COMPONENT = {"mapped", "merged", "native", "placeholder", "stand-in"}
NEEDS_REASON = {"merged", "native", "placeholder", "blocked", "dropped", "stand-in"}


def _plan_dir(flow_name: str) -> Path:
    return common.component_type_dir(flow_name, "plan")


def ir_path(flow_name: str) -> Path:
    return _plan_dir(flow_name) / "source-ir.json"


def coverage_path(flow_name: str) -> Path:
    return _plan_dir(flow_name) / "coverage.json"


def expected_items(ir: ir_mod.IntegrationIR) -> dict[str, str]:
    """Every source item that must be accounted for in the Boomi design: id -> label."""
    items: dict[str, str] = {}
    for svc in sorted((ir.consolidation or {}).get("service_to_component", {})):
        items[f"flow:{svc}"] = f"source flow service {svc}"
    for s in ir.steps:
        items[f"step:{s.id}"] = f"{s.type} @ {s.source_locator}"
    for i, m in enumerate(ir.mappings):
        items[f"map#{i}:{m.source}"] = f"mapping {m.source} -> {m.target}"
    for c in ir.connections:
        items[f"conn:{c.logical_name}"] = f"connection/call {c.logical_name} ({c.connector})"
    for c in ir.contracts:
        items[f"contract:{c.name}"] = f"data contract {c.name}"
    return items


def init_coverage(flow_name: str, ir: ir_mod.IntegrationIR | None = None, overwrite: bool = False) -> Path:
    if ir is None:
        ir = ir_mod.IntegrationIR.from_json(ir_path(flow_name))
    else:
        ir.to_json(ir_path(flow_name))
    path = coverage_path(flow_name)
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() and not overwrite else {}
    old_items = existing.get("items", {})
    cons = ir.consolidation or {}
    items = {}
    step_comp = {st.id: (st.config or {}).get("boomi_component", "") for st in ir.steps}
    for k, label in expected_items(ir).items():
        entry = {"label": label, "disposition": "unmapped", "boomi_component": "", "boomi_shape": "", "reason": ""}
        if k.startswith("flow:"):
            entry["suggested_component"] = cons.get("service_to_component", {}).get(k[5:], "")
        elif k.startswith("step:"):
            entry["suggested_component"] = step_comp.get(k[5:], "")
        elif k.startswith("map#"):
            svc = k.split(":", 1)[1].split(":")[0].split(".pipeline")[0] if ":" in k else ""
            s2c_ = cons.get("service_to_component", {})
            entry["suggested_component"] = s2c_.get(svc) or next((v for sv, v in s2c_.items() if k.split(":", 1)[1].startswith(sv)), "")
        entry.update({f: v for f, v in old_items.get(k, {}).items() if f != "label"})
        items[k] = entry
    data = {
        "flow_name": flow_name,
        "source_id": ir.source_id,
        "main_processes": existing.get("main_processes") or [i["process"] for i in cons.get("integrations", [])],
        "components": existing.get("components", []),
        "items": items,
    }
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def check(flow_name: str, stage: str = "plan") -> tuple[bool, list[str], list[str], dict]:
    errors: list[str] = []
    warnings: list[str] = []
    stats = {"expected": 0, "covered": 0, "unmapped": 0, "missing": 0}

    ip, cp = ir_path(flow_name), coverage_path(flow_name)
    if not ip.exists():
        return False, [f"source IR not saved ({ip}) — /analyze must save it"], warnings, stats
    if not cp.exists():
        return False, [f"coverage matrix missing ({cp}) — run `coverage_verifier.py init`, then fill it in /migration-plan"], warnings, stats

    ir = ir_mod.IntegrationIR.from_json(ip)
    cov = json.loads(cp.read_text(encoding="utf-8"))
    expected = expected_items(ir)
    items = cov.get("items", {})
    # In a Step-0 folder (one interface, or the project's shared folder), verify only the
    # source items that belong to this folder's components.
    import output_layout
    meta = output_layout.project_meta(flow_name)
    if meta:
        import component_registry as _reg
        mine = set(meta.get("members", [])) | set(_reg.load_registry(flow_name))
        expected = {k: v for k, v in expected.items()
                    if (items.get(k, {}).get("boomi_component") or items.get(k, {}).get("suggested_component")) in mine}
        items = {k: v for k, v in items.items() if k in expected}
        cov = {**cov, "main_processes": [m for m in cov.get("main_processes", []) if m in mine],
               "components": [c for c in cov.get("components", []) if c in mine or c in set(_reg.load_registry(flow_name))]}
    components = set(cov.get("components", []))
    mains = cov.get("main_processes", [])
    stats["expected"] = len(expected)
    try:
        import build_readiness
        _rd = build_readiness.load(flow_name)
        blocked_set = set(_rd.get("blocked", []))
        stand_ins = {p["process"] for p in _rd.get("placeholder_processes", [])}
        pend = _rd.get("pending_lookups", [])
        if pend and stage == "plan":
            errors.append(f"documentation lookup pending for {', '.join(pend)}: look each one up in the official vendor / "
                          "Boomi documentation and record it (build_readiness.py lookups / lookup) before APPROVE PLAN")
    except FileNotFoundError:
        blocked_set, stand_ins = set(), set()
        warnings.append("readiness.json not found — run `coverage_verifier.py gaps` (build_readiness) first")

    if not mains and not (meta and meta.get("kind") == "shared"):
        errors.append("no main process declared (main_processes is empty)")
    for m in mains:
        if not m.startswith(MAIN_PREFIX):
            errors.append(f"main process '{m}' must be named {MAIN_PREFIX}<IntegrationName>")
        if m not in components and m not in blocked_set:
            errors.append(f"main process '{m}' is not listed in components")
    ncons = len((ir.consolidation or {}).get("integrations", []))
    if ncons and len(mains) != ncons and not meta:
        warnings.append(f"{ncons} integration(s) detected in source but {len(mains)} main process(es) declared — confirm redesign")

    for k, label in expected.items():
        e = items.get(k)
        if e is None:
            stats["missing"] += 1
            errors.append(f"MISSED: {k} — {label} is not in the coverage matrix")
            continue
        d = e.get("disposition", "unmapped")
        if d not in DISPOSITIONS:
            stats["unmapped"] += 1
            errors.append(f"UNMAPPED: {k} — {label}")
            continue
        problem = False
        if d == "placeholder" and not k.startswith("conn:"):
            errors.append(f"{k}: process logic cannot be a placeholder value — map it, mark it 'blocked' with the gap id, "
                          f"or 'stand-in' when it is built as a placeholder process"); problem = True
        if d == "stand-in" and e.get("boomi_component", "") not in stand_ins:
            errors.append(f"{k}: 'stand-in' needs a placeholder process listed in readiness.json "
                          f"(placeholder_processes), not '{e.get('boomi_component', '')}'"); problem = True
        if d == "mapped" and str(e.get("boomi_component", "")).startswith("PLACEHOLDER_"):
            errors.append(f"{k}: a PLACEHOLDER_ process is a 'stand-in', not 'mapped'"); problem = True
        if d == "blocked":
            comp_ = e.get("boomi_component", "")
            if comp_ and comp_ not in blocked_set:
                errors.append(f"{k}: marked blocked but {comp_} is not BLOCKED in readiness.json"); problem = True
        if d in NEEDS_COMPONENT:
            comp = e.get("boomi_component", "")
            if not comp:
                errors.append(f"{k}: disposition '{d}' needs boomi_component"); problem = True
            elif comp not in components:
                errors.append(f"{k}: boomi_component '{comp}' is not a declared component"); problem = True
        if d in NEEDS_REASON and not (e.get("reason") or "").strip():
            errors.append(f"{k}: disposition '{d}' needs a reason"); problem = True
        if not problem:
            stats["covered"] += 1
    for k in items:
        if k not in expected:
            warnings.append(f"{k}: in coverage matrix but not in source IR (stale?)")

    if stage == "built":
        import component_registry as registry
        reg = registry.load_registry(flow_name)
        for c in sorted(components):
            if c not in reg:
                errors.append(f"component '{c}' declared in plan but not generated (not in component registry)")
        # Post-approval the plan is final: report gaps, never block or loop back to planning.
        warnings = [f"coverage: {e}" for e in errors] + warnings
        errors = []
    return (not errors), errors, warnings, stats


def gap_report(flow_name: str) -> Path:
    """Classify every gap (BLOCKER / REVIEW / PLACEHOLDER / INFO) and every component
    (BUILDABLE / REVIEW / BLOCKED) via build_readiness; writes readiness.json + gap-report.md."""
    import build_readiness
    d = build_readiness.assess(flow_name)
    path = _plan_dir(flow_name) / "gap-report.md"
    path.write_text(build_readiness.render_md(d), encoding="utf-8")
    return path


def render(flow_name: str, stage: str = "plan") -> tuple[bool, str]:
    ok, errors, warnings, st = check(flow_name, stage)
    lines = [
        "Source Coverage Verification",
        "=" * 28,
        "",
        f"Status: {'PASSED' if ok else 'FAILED'}",
        f"  Source items expected: {st['expected']}",
        f"  Accounted for:         {st['covered']}",
        f"  Unmapped:              {st['unmapped']}",
        f"  Missed (not in matrix): {st['missing']}",
        "",
    ]
    if warnings:
        lines += ["Warnings:"] + [f"  - {w}" for w in warnings] + [""]
    if errors:
        lines += ["Errors:"] + [f"  - {e}" for e in errors] + [""]
    return ok, "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init")
    i.add_argument("--flow-name", required=True)
    i.add_argument("--ir-json", type=Path, help="IR JSON from a parser's --json output (saved as source-ir.json)")
    i.add_argument("--overwrite", action="store_true")
    g = sub.add_parser("gaps")
    g.add_argument("--flow-name", required=True)
    c = sub.add_parser("check")
    c.add_argument("--flow-name", required=True)
    c.add_argument("--stage", choices=["plan", "built"], default="plan")
    a = ap.parse_args()

    if a.cmd == "init":
        ir = None
        if a.ir_json:
            ir = ir_mod.IntegrationIR.from_dict(json.loads(a.ir_json.read_text(encoding="utf-8")))
        p = init_coverage(a.flow_name, ir, a.overwrite)
        print(f"Coverage matrix written: {p}")
        return 0
    if a.cmd == "gaps":
        print(f"Gap report written: {gap_report(a.flow_name)}")
        return 0
    ok, text = render(a.flow_name, a.stage)
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
