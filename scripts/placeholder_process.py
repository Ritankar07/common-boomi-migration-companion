"""
placeholder_process.py — builds the placeholder subprocesses that stand in for missing logic,
so an integration with a gap is still built end to end instead of being held back. They come
from build_readiness.py: automatically for every logic gap while the integration's unknown
logic is at most the C22 threshold, or because the architect asked
(`MODIFY PLAN: <gap> placeholder [passthrough]`).

A placeholder process is NOT a skeleton nobody asked for. It exists only for a gap listed in
MigrationPlan/readiness.json -> placeholder_processes (build_readiness.py placeholder), and it is:
  - named PLACEHOLDER_<Subject>_<gap id> and labelled [PLACEHOLDER-PROCESS] so it can't be mistaken
    for real logic;
  - called by the MAIN_ / Common_ process at the position of the missing step (Process Call);
  - mode "fail" (default): raises an Exception naming the gap, so each document that reaches it
    fails through the caller's standard error path (AUDIT ERROR + ERROR HANDLER) and nothing is
    silently lost or half-processed; mode "passthrough": returns the documents unchanged, for
    testing the rest of the pipeline;
  - recorded in placeholders.json (kind PLACEHOLDER_PROCESS) and listed in the validation report;
  - refused for PROD by `check --env prod` (run by /deploy).

Usage:
  python scripts/placeholder_process.py list   --flow-name <plan-key or output folder>
  python scripts/placeholder_process.py build  --flow-name <output folder>    # writes processes/PLACEHOLDER_*.xml for that folder
  python scripts/placeholder_process.py call-shape --name PLACEHOLDER_X_G1a2b3c --shape 7 --x 400 --y 96 --to shape8
  python scripts/placeholder_process.py check  --flow-name <output folder> [--env stg|prod]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import boomi_common as common

TAG = "[PLACEHOLDER-PROCESS]"


def _readiness(flow: str) -> dict:
    p = common.plan_dir(flow) / "readiness.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def placement(readiness: dict) -> dict[str, dict]:
    """process -> {"where": "interface" | "shared", "main": MAIN_x | None, ...entry}.
    One integration's own gap goes in that interface's folder; a gap of a Common_ subprocess or
    of several integrations goes in the project's shared folder (built once, called by all)."""
    out = {}
    for p in readiness.get("placeholder_processes", []):
        comps = p.get("components", [])
        mains = [c for c in comps if c.startswith("MAIN_")]
        if len(comps) == 1 and len(mains) == 1:
            out[p["process"]] = {**p, "where": "interface", "main": mains[0]}
        else:
            out[p["process"]] = {**p, "where": "shared", "main": None}
    return out


def for_folder(flow: str) -> list[dict]:
    """The placeholder processes that belong in this output folder (per its project.json)."""
    meta_p = common.plan_dir(flow) / "project.json"
    meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
    place = placement(_readiness(flow))
    if not meta:  # before Step 0 (plan key): everything
        return list(place.values())
    if meta.get("kind") == "shared":
        return [p for p in place.values() if p["where"] == "shared"]
    members = set(meta.get("members", []))
    return [p for p in place.values() if p["where"] == "interface" and p["main"] in members]


def _pv_static(key: int, text: str) -> str:
    return (f'<parametervalue key="{key}" usesEncryption="false" valueType="static">'
            f'<staticparameter staticproperty="{escape(text, {chr(34): "&quot;"})}"/></parametervalue>')


def render_process(p: dict, folder_id: str = "") -> str:
    """Component XML of one placeholder subprocess (Passthrough start, Try/Catch, labelled
    Notify, then Exception (fail) or Return Documents (passthrough); catch re-throws)."""
    name, gap, mode = p["process"], p["gap"], p.get("mode", "fail")
    finding = " ".join(p.get("finding", "").split())[:300]
    used_by = ", ".join(p.get("components", [])) or "project"
    notify_msg = (f"{TAG} {name} stands in for gap {gap} (used by {used_by}): {finding} "
                  f"Replace it with the real logic before PROD.")
    # shape6 "Done" is the subprocess's one return path in both modes, so the caller's Process
    # Call is wired to its next step now and needs no change when the real logic replaces the
    # Try path. In fail mode nothing reaches it until then.
    done = (f'<shape image="returndocuments_icon" name="shape6" shapetype="returndocuments" userlabel="Done" x="864.0" y="96.0">'
            f'<configuration><returndocuments label="Done"/></configuration><dragpoints/></shape>')
    if mode == "fail":
        nxt = "shape4"
        end = (f'<shape image="exception_icon" name="shape4" shapetype="exception" userlabel="{escape(TAG)} {gap} has no implementation yet" x="672.0" y="96.0">'
               f'<configuration><exception stopProcessReturnSingleDoc="false" stopsingledoc="true" title="{escape(name)}">'
               f'<exMessage>{escape(TAG)} {escape(name)}: gap {gap} has no implementation yet ({{1}}). Replace this placeholder process.</exMessage>'
               f'<exParameters>{_pv_static(0, finding[:180])}</exParameters></exception></configuration><dragpoints/></shape>') + done
    else:
        nxt = "shape6"
        end = done
    rethrow = (f'<shape image="exception_icon" name="shape5" shapetype="exception" userlabel="Re-throw to caller" x="480.0" y="256.0">'
               f'<configuration><exception stopProcessReturnSingleDoc="false" stopsingledoc="true" title="{escape(name)} failed">'
               f'<exMessage>{escape(name)}: {{1}}</exMessage><exParameters><parametervalue key="0" usesEncryption="false" valueType="track">'
               f'<trackparameter defaultValue="" propertyId="meta.base.catcherrorsmessage" propertyName="Base - Try/Catch Message"/>'
               f'</parametervalue></exParameters></exception></configuration><dragpoints/></shape>')
    how = "Architect override (MODIFY PLAN)" if p.get("auto") is False else "Built automatically for missing logic (C22)"
    desc = (f"{TAG} {how}, gap {gap}. Mode: {mode}. Note: stands in for: {finding}. "
            f"Used by: {used_by}. Must be replaced before PROD.")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<bns:Component xmlns:bns="http://api.platform.boomi.com/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'name="{escape(name)}" type="process"' + (f' folderId="{escape(folder_id)}"' if folder_id else "") + '>'
        '<bns:encryptedValues/>'
        f'<bns:description>{escape(desc)}</bns:description>'
        '<bns:object><process allowSimultaneous="false" enableUserLog="false" processLogOnErrorOnly="false" '
        'purgeDataImmediately="false" stopProcessingIfZeroDocuments="true" updateRunDates="false" workload="general"><shapes>'
        '<shape image="start" name="shape1" shapetype="start" userlabel="" x="48.0" y="96.0"><configuration><passthroughaction/></configuration>'
        '<dragpoints><dragpoint name="shape1.dragpoint1" toShape="shape2" x="224.0" y="104.0"/></dragpoints></shape>'
        '<shape image="catcherrors_icon" name="shape2" shapetype="catcherrors" userlabel="" x="240.0" y="96.0">'
        '<configuration><catcherrors catchAll="true" retryCount="0"/></configuration><dragpoints>'
        '<dragpoint identifier="default" name="shape2.dragpoint1" text="Try" toShape="shape3" x="416.0" y="104.0"/>'
        '<dragpoint identifier="error" name="shape2.dragpoint2" text="Catch" toShape="shape5" x="368.0" y="264.0"/></dragpoints></shape>'
        f'<shape image="notify_icon" name="shape3" shapetype="notify" userlabel="{escape(TAG)} {gap}" x="448.0" y="96.0">'
        f'<configuration><notify disableEvent="true" enableUserLog="false" perExecution="true" title="">'
        f'<notifyMessage>{escape(notify_msg)}</notifyMessage><notifyMessageLevel>WARNING</notifyMessageLevel><notifyParameters/>'
        '</notify></configuration><dragpoints><dragpoint name="shape3.dragpoint1" toShape="{nxt}" x="640.0" y="104.0"/></dragpoints></shape>'
        + end + rethrow +
        '</shapes></process></bns:object></bns:Component>'
    )


def call_shape(name: str, shape: int, x: float, y: float, to: str) -> str:
    """Process Call shape for the MAIN_ / Common_ caller, at the missing step's position, wired
    to the caller's next step through the placeholder's "Done" return path. abort=true: the
    placeholder's error (fail mode) reaches the caller's Try/Catch."""
    if not to:
        raise ValueError("--to <next shape> is required: the call is wired to the caller's next step")
    ret = '<returnpaths><returnpaths childShapeName="shape6"/></returnpaths>'
    drag = f'<dragpoint identifier="shape6" name="shape{shape}.dragpoint1" text="Done" toShape="{to}" x="{x + 176}" y="{y + 8}"/>'
    return (f'<shape image="processcall_icon" name="shape{shape}" shapetype="processcall" userlabel="{escape(TAG)} {escape(name)}" x="{x}" y="{y}">'
            f'<configuration><processcall abort="true" processId="{{{{component:{escape(name)}}}}}" wait="true"><parameters/>{ret}'
            f'</processcall></configuration><dragpoints>{drag}</dragpoints></shape>')


def build(flow: str) -> list[Path]:
    import placeholder_registry
    out = []
    pdir = common.component_type_dir(flow, "process")
    for p in for_folder(flow):
        f = pdir / f"{p['process']}.xml"
        f.write_text(render_process(p), encoding="utf-8")
        if not any(e["component"] == p["process"] for e in placeholder_registry.load(flow)):
            placeholder_registry.record(flow, p["process"], "logic", "PLACEHOLDER_PROCESS",
                                        f"gap {p['gap']} ({p['mode']}): {p['finding'][:200]}")
        out.append(f)
    common.log_activity("placeholder_processes_built", {"flow_name": flow, "processes": [x.stem for x in out]})
    return out


def check(flow: str, env: str = "stg") -> list[str]:
    """Placeholder processes still present in this folder (files or planned). PROD refuses them."""
    present = {p["process"] for p in for_folder(flow)}
    pdir = common.flow_output_dir(flow) / "processes"
    if pdir.is_dir():
        present |= {f.stem for f in pdir.glob("PLACEHOLDER_*.xml")}
    return sorted(present)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("list", "build"):
        sub.add_parser(c).add_argument("--flow-name", required=True)
    cs = sub.add_parser("call-shape")
    cs.add_argument("--name", required=True); cs.add_argument("--shape", type=int, required=True)
    cs.add_argument("--x", type=float, default=400.0); cs.add_argument("--y", type=float, default=96.0)
    cs.add_argument("--to", required=True, help="the caller's next shape")
    ck = sub.add_parser("check"); ck.add_argument("--flow-name", required=True)
    ck.add_argument("--env", choices=["stg", "prod"], default="stg")
    a = ap.parse_args()
    try:
        if a.cmd == "list":
            items = for_folder(a.flow_name)
            if not items:
                print("No placeholder processes (no missing logic to stand in for).")
            for p in items:
                print(f"{p['process']}  [{p['mode']}]  gap {p['gap']}  -> {p['where']}"
                      f"{' (' + p['main'] + ')' if p.get('main') else ''}  used by {', '.join(p['components']) or 'project'}")
        elif a.cmd == "build":
            files = build(a.flow_name)
            print("\n".join(f"Written: {f}" for f in files) or "Nothing to build for this folder.")
        elif a.cmd == "call-shape":
            print(call_shape(a.name, a.shape, a.x, a.y, a.to))
        else:
            left = check(a.flow_name, a.env)
            if not left:
                print("OK: no placeholder processes.")
                return 0
            if a.env == "prod":
                print(f"REFUSED: {len(left)} placeholder process(es) still stand in for missing logic: {', '.join(left)}. "
                      f"Replace them (MODIFY PLAN: <gap> <the missing information>, then /migrate) before PROD.")
                return 1
            print(f"WARNING: {len(left)} placeholder process(es) deployed to {a.env.upper()}: {', '.join(left)}")
    except (common.ConfigError, FileNotFoundError, KeyError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
