"""
plan_considerations.py — the "Considerations" list of a migration plan.

/migration-plan no longer asks the architect design questions. It applies industry-standard
Boomi defaults (.github/boomi-production-standards.md §8) and records every decision it took
on the architect's behalf as a numbered consideration. The architect reviews the list with the
plan and changes anything with MODIFY PLAN, which calls `set` / `scope` / `reset` here. The
effective decisions are what /migrate builds.

Considerations come from:
  C01-C19  standard design decisions, each applied to the integrations it concerns (API,
           event/listener, scheduled/batch), plus the output-folder prefix and the handlers
  G<id>    gaps from readiness.json:
             REVIEW gaps      -> the standard handling applied (DEFAULT_HANDLING)
             project-wide gap -> applied to all integrations (narrow with `scope`)
             LOOKUP           -> about a well-known application: looked up in official
                                 documentation first (the plan can't be approved while one is pending)
             PLACEHOLDER_PROCESS -> missing logic built as a named placeholder subprocess with a
                                 note, automatically (unknown logic at most C22) or by the
                                 architect; replace it before PROD. `--value block` keeps it blocking.
             BLOCKER          -> "Not built": most of the integration's logic is unknown (above
                                 C22), nothing to put a placeholder in, or kept blocking. Supply
                                 it with `set --id G<id> --value "..."`, or force a placeholder
                                 with `--value placeholder`.
  C22      unknown-logic threshold (default 50%): `set --id C22 --value 70%`

Usage:
  python scripts/plan_considerations.py build  --flow-name N
  python scripts/plan_considerations.py show   --flow-name N
  python scripts/plan_considerations.py set    --flow-name N --id C09 --value "5 retries" [--integration MAIN_X ...]
  python scripts/plan_considerations.py set    --flow-name N --id G1a2b3c --value "CRM = Salesforce REST API, Account object"
  python scripts/plan_considerations.py set    --flow-name N --id C01 --value OrderMgmt      # or --value standalone
  python scripts/plan_considerations.py scope  --flow-name N --id G1a2b3c --integration MAIN_A [--integration MAIN_B]
  python scripts/plan_considerations.py set    --flow-name N --id G1a2b3c --value placeholder              # placeholder process, raises an error
  python scripts/plan_considerations.py set    --flow-name N --id G1a2b3c --value "placeholder passthrough"  # placeholder process, passes documents through
  python scripts/plan_considerations.py set    --flow-name N --id BLOCKERS --value placeholder             # every open blocker that can take one
  python scripts/plan_considerations.py set    --flow-name N --id G1a2b3c --value block                    # no placeholder: keep it blocking
  python scripts/plan_considerations.py set    --flow-name N --id C22 --value 70%                          # block above 70% unknown logic
  python scripts/plan_considerations.py reset  --flow-name N --id C09
  python scripts/plan_considerations.py reset  --flow-name N --id G1a2b3c      # undo a gap's resolution / placeholder
  python scripts/plan_considerations.py effective --flow-name N --id C09 --integration MAIN_X
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from pathlib import Path

import boomi_common as common
import build_readiness as br
import output_layout as ol

# MODIFY PLAN: <gap> placeholder [passthrough | fail]
PLACEHOLDER_VALUE = re.compile(r"placeholder(?:[ -]process)?(?:\s+(pass-?through|fail))?")

API, EVENT, BATCH, UNKNOWN = "api", "event", "batch", "unknown"
CLASS_LABEL = {API: "API / webhook", EVENT: "event / listener", BATCH: "scheduled / batch", UNKNOWN: "trigger unknown"}

# id, area, applies to (classes or "all"), default decision, basis
STANDARD: list[tuple[str, str, object, str, str]] = [
    ("C02", "Process structure", "all",
     "LISTENER_ (API / listener triggers only) -> MAIN_ (all logic and mappings) -> Common_ only for logic used by 2+ integrations.",
     "Production standard §2"),
    ("C05", "Correlation id", "all",
     "The Boomi execution id, unless the source message carries a business correlation id (then that field).",
     "Production standard §4; CORRELATION_ID_SOURCE"),
    ("C06", "Error behaviour (API)", [API],
     "The listener returns a JSON error body: 4xx for validation and business errors, 500 for technical errors, "
     "503 / 504 when a downstream system is unavailable or times out. No stack traces.",
     "Production standard §3"),
    ("C07", "Error behaviour (event / listener)", [EVENT],
     "A failing message fails the execution (Exception) after AUDIT ERROR and the ERROR HANDLER, so the "
     "listener's redelivery / dead-letter policy applies and no message is lost silently.",
     "At-least-once messaging practice"),
    ("C08", "Error behaviour (scheduled / batch)", [BATCH],
     "Failing documents are caught individually (AUDIT ERROR + ERROR HANDLER); the execution is marked failed "
     "so monitoring alerts on it. Successful documents are not rolled back.",
     "Production standard §2-3"),
    ("C09", "Retries", "all",
     "On the connector operation's own Try/Catch: HTTP / network calls 3 retries; database writes 1 retry only "
     "when the write is idempotent, otherwise none; transformations are never retried.",
     "Production standard §3"),
    ("C10", "Timeouts", "all",
     "Outbound HTTP connect timeout 10 s. Read timeout 25 s in API integrations (keeps the response inside a "
     "typical 30 s gateway limit) and 120 s in event / batch integrations.",
     "Industry default for synchronous APIs"),
    ("C11", "Idempotency", [EVENT, BATCH],
     "Duplicates are handled with the source's natural business key: an upsert where the target supports it, "
     "otherwise a Cross Reference / Document Cache / target lookup before insert. The blueprint names the key.",
     "Production standard §5"),
    ("C12", "Idempotency (API)", [API],
     "No duplicate check: GET / PUT / DELETE are idempotent by method; POST behaves as in the source.",
     "HTTP semantics (RFC 9110)"),
    ("C13", "Ordering", "all",
     "Preserved only where the source enforced it (single-threaded listener, sequential queue): that listener "
     "gets allowSimultaneous=false. Otherwise documents are processed in parallel.",
     "Production standard §5"),
    ("C14", "Volumes and paging", "all",
     "Every query connector call is paged. Flow Control batching (100 documents per unit) is used only where "
     "the source batches or shows large volumes. Profiles use the cardinality from the source contracts.",
     "Production standard §5"),
    ("C15", "Delta / last-run state", [BATCH],
     "Where the source reads deltas: the lastsuccessful date parameter (updateRunDates=true) or a persisted "
     "process property. Never a hard-coded date.",
     "Production standard §5"),
    ("C16", "Process options", "all",
     "As recommended by Boomi per start-step type (references/components/process_component.md): listeners "
     "allowSimultaneous=true / updateRunDates=false; scheduled (No Data) false / true; Passthrough MAIN_ / "
     "Common_ false / false; workload=general; processLogOnErrorOnly=false; purgeDataImmediately=false.",
     "Boomi recommended process options"),
    ("C17", "Logging and data protection", "all",
     "Payloads are never logged (no Notify of current documents). Credentials and environment values are "
     "placeholders set through connection / environment extensions (EXT_, PP_).",
     "Production standard §2, §4"),
    ("C18", "Connectors and mapping", "all",
     "HTTP Client connector for REST / HTTP calls (REST Client only where the copilot-instructions rule allows); "
     "a Marketplace connector when one exists for the system. One Map per input message, with lookups and "
     "external calls inside the map.",
     "Copilot instructions; production standard §2"),
    ("C19", "Naming", "all",
     "LISTENER_ / MAIN_ / Common_ for processes; LTM convention for the rest (CONN_, MAP_<Source>_TO_<Target>, "
     "<Entity>_<Direction>_<Format>, PP_, EXT_, XREF_, CACHE_, ROUTE_).",
     "Production standard §6"),
]


def plan_file(flow: str, name: str) -> Path:
    return common.component_type_dir(flow, "plan") / name


def _load_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def classify(trigger: str, integ: dict | None = None) -> str:
    t = (trigger or "").lower()
    integ = integ or {}
    if integ.get("kind") == "api" or re.search(r"\b(api|http|https|rest|soap|wss|webhook|endpoint|web ?service)\b", t):
        return API
    if re.search(r"listener|jms|\bmq\b|queue|kafka|topic|event|message|subscribe|amqp|sqs|service ?bus", t) or integ.get("is_listener"):
        return EVENT
    if re.search(r"schedul|timer|cron|startup|poll|batch|job|file|sftp|ftp|interval|daily|hourly", t):
        return BATCH
    return UNKNOWN


def integrations(flow: str) -> dict[str, str]:
    """MAIN_ name -> trigger class, from the IR consolidation (fallback: the IR trigger)."""
    ir = _load_json(plan_file(flow, "source-ir.json"))
    cons = ir.get("consolidation") or {}
    out = {}
    for i in cons.get("integrations", []):
        out[i["process"]] = classify(str(i.get("trigger") or i.get("kind") or ""), i)
    if not out:
        trig = (ir.get("trigger") or {}).get("type", "")
        out[f"MAIN_{common.safe_name(ir.get('source_id', flow))}"] = classify(trig)
    return out


def build(flow: str) -> dict:
    path = plan_file(flow, "considerations.json")
    prev = _load_json(path)
    overrides: dict = prev.get("overrides", {})
    ints = integrations(flow)
    readiness = br.load(flow)
    comps = readiness.get("components", {})
    buildable_ints = {c for c, v in comps.items() if v["kind"] == "integration" and v["status"] != "BLOCKED"} or set(ints)
    session = ol.load_session()
    items: list[dict] = []

    def add(cid, area, applies, decision, basis, kind="standard", change=None):
        item = {"id": cid, "area": area, "applies_to": applies, "decision": decision, "basis": basis,
                "kind": kind, "change": change or f'MODIFY PLAN: {cid} <new decision> [for MAIN_x]'}
        ov = overrides.get(cid)
        if ov:
            item["overrides"] = ov
        items.append(item)

    pre = ol.folder_prefix(session)
    example = next(iter(sorted(ints)), "MAIN_Interface")
    add("C01", "Output folders", ["all"],
        f"migration-output/{ol.folder_for(example, session)}/ per interface"
        + (f" (prefix '{pre}' = {'project short name' if 'folder_prefix' not in session else 'set in the plan'})" if pre
           else " (standalone: no prefix)")
        + (f"; shared components in {ol.shared_folder(session, flow)}/" if any(v['kind'] == 'common' for v in comps.values()) else ""),
        "Session default: the source subfolder is the project, prefix = its suggested short name",
        kind="config", change="MODIFY PLAN: C01 <ShortName> | standalone (before /migrate)")

    hj = _load_json(plan_file(flow, "handlers.json"))
    for cid, kind in (("C03", "error"), ("C04", "audit")):
        h = hj.get(kind, {})
        if h.get("mode") == "process_route":
            dec = f"Project {kind} handler via Process Route {h.get('process_route_id')} (verified), keys {h.get('route_keys')}"
        elif h:
            dec = "[PLACEHOLDER] Notify slots" + (f" - {h['notes'][-1]}" if h.get("notes") else "") + \
                  "; swapped for the real handler later without redesign"
        else:
            dec = "Not resolved yet - run handler_config.py auto"
        if kind == "audit":
            dec += ". Audits START / END / ERROR, metadata only (never the payload)."
        add(cid, f"{kind.capitalize()} handler", ["all"], dec, ".env handler settings; production standard §4", kind="config",
            change=f"MODIFY PLAN: {cid} <Process Route ID + route key(s) + property map>  (written to .env, then handler_config.py auto)")

    for cid, area, applies, decision, basis in STANDARD:
        if applies == "all":
            targets = sorted(ints)
        else:
            targets = sorted(n for n, c in ints.items() if c in applies)
        if not targets:
            continue
        add(cid, area, targets if applies != "all" else ["all"], decision, basis)

    unknown = sorted(n for n, c in ints.items() if c == UNKNOWN and n in buildable_ints)
    if unknown:
        add("C20", "Trigger type", unknown,
            "The trigger type could not be classified, so the event / listener defaults (C07, C11) apply.",
            "Safe default (no message loss, duplicates checked)")

    pct = int(round(float(readiness.get("unknown_threshold", br.DEFAULT_UNKNOWN_THRESHOLD)) * 100))
    add("C22", "Missing logic", ["all"],
        f"Missing logic does not stop the build: each gap is built as a named placeholder process with a note, and the "
        f"rest of the integration is built. An integration is not built only when more than {pct}% of its logic is "
        "unknown, or when there is nothing to put a placeholder in. Gaps about well-known applications are looked up "
        "in official vendor and Boomi documentation first.",
        "Production standard §1", kind="config",
        change=f"MODIFY PLAN: C22 <percent>  (now {pct}%)  ·  MODIFY PLAN: <gap> block  keeps one gap blocking")

    n_ph = sum(1 for g in readiness.get("gaps", []) if g["severity"] == "PLACEHOLDER")
    if n_ph:
        add("C21", "Unknown values", ["all"],
            f"{n_ph} connection / credential / environment finding(s) become <PLACEHOLDER_*> values, listed in the "
            "placeholder plan and set later as environment extensions through the Platform API.",
            "Production standard §1", kind="config", change="Set the real values with boomi_platform.py extensions apply in /deploy (no UI step)")

    for g in readiness.get("gaps", []):
        scope = g.get("components") or ["project"]
        if g["severity"] == "REVIEW":
            add(g["id"], f"Review item ({g['category']})", scope,
                g.get("resolution") or g.get("default_handling") or br.DEFAULT_HANDLING["unclassified"],
                "Architect (MODIFY PLAN)" if g.get("resolution") else "Standard handling: " + g["finding"],
                kind="review", change=f'MODIFY PLAN: {g["id"]} <how it should be handled>')
        elif g["severity"] == "LOOKUP":
            lk = g["lookup"]
            add(g["id"], f"Look up first ({', '.join(lk['apps'])})", scope,
                f"Before this can count as a blocker, look it up: {g['finding']}",
                "Well-known application: local Boomi references, then official vendor / Boomi documentation", kind="lookup",
                change=f'build_readiness.py lookup --gap {g["id"]} --found "<details>" --source <official URL>  or  '
                       f'--not-found --searched "<queries>"  (done by Copilot in /analyze; you can also MODIFY PLAN: {g["id"]} <the information>)')
        elif g["severity"] == "BLOCKER":
            add(g["id"], "NOT BUILT - " + ("most of the logic is unknown" if "most of the logic" in g.get("blocked_reason", "")
                                           else "information needed"), scope,
                f"Needed: {g['finding']}" + (f" — {g['blocked_reason']}" if g.get("blocked_reason") else "")
                + (" (project-wide: applied to all integrations; narrow it with scope)"
                   if g.get("scope", "").startswith("project") else ""),
                "Missing logic is never guessed (C22)", kind="blocker",
                change=f'MODIFY PLAN: {g["id"]} <the missing information>'
                       + (f'  or  MODIFY PLAN: {g["id"]} placeholder' if g["category"] not in br.NO_PLACEHOLDER
                          else f"  ({br.NO_PLACEHOLDER[g['category']]})")
                       + (f'  or  MODIFY PLAN: {g["id"]} applies to MAIN_x' if g.get("scope", "").startswith("project") else ""))
        elif g["severity"] == "PLACEHOLDER_PROCESS":
            auto = g.get("placeholder_auto")
            lk = g.get("lookup") or {}
            note = (f" Looked up in official documentation, not found ({lk.get('searched', '')})."
                    if lk.get("status") == "not-found" else "")
            add(g["id"], "Built with a placeholder process" + (" (automatic)" if auto else ""), scope,
                f"{g['placeholder_process']} stands in for: {g['finding']} — "
                + ("raises an error (fails the document through the standard error path) until replaced."
                   if g.get("placeholder_mode") == "fail" else "passes documents through unchanged until replaced.") + note,
                ("C22: missing logic is built as a placeholder" if auto else "Architect override (MODIFY PLAN)")
                + "; /deploy refuses PROD until it is replaced", kind="placeholder",
                change=f'MODIFY PLAN: {g["id"]} <the missing information>  (replaces the placeholder)  or  '
                       f'MODIFY PLAN: {g["id"]} placeholder {"passthrough" if g.get("placeholder_mode") == "fail" else "fail"}  or  '
                       f'MODIFY PLAN: {g["id"]} block' + ("" if auto else f'  or  MODIFY PLAN: {g["id"]} reset'))
        elif g["severity"] == "RESOLVED":
            from_docs = (g.get("lookup") or {}).get("status") == "found" and g["id"] not in readiness.get("resolutions", {})
            add(g["id"], "Resolved gap" + (" (from official documentation)" if from_docs else ""), scope,
                f"Resolved: {g.get('resolution', '')}",
                "Official documentation: " + ", ".join(g["lookup"].get("sources", [])) if from_docs else "Architect (MODIFY PLAN)",
                kind="resolved", change=f'MODIFY PLAN: {g["id"]} <corrected information>')

    order = {"config": 0, "standard": 0, "review": 1, "lookup": 2, "blocker": 3, "placeholder": 4, "resolved": 5}
    items.sort(key=lambda i: (order[i["kind"]], i["id"]))
    out = {"flow_name": flow, "integrations": {n: CLASS_LABEL[c] for n, c in sorted(ints.items())},
           "blocked": readiness.get("blocked", []), "items": items, "overrides": overrides}
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    plan_file(flow, "considerations.md").write_text(render_md(out), encoding="utf-8")
    return out


def render_md(d: dict) -> str:
    lines = [f"# Plan Considerations - {d['flow_name']}", "",
             "Decisions this plan takes by default, following Boomi and industry standards. Nothing here was "
             "asked; review it and change anything with `MODIFY PLAN: <id> <change>` (several changes can go in "
             "one message). Then `APPROVE PLAN`.", "",
             "| Integration | Trigger type |", "|---|---|"]
    for n, c in d["integrations"].items():
        lines.append(f"| {n}{' (BLOCKED)' if n in d['blocked'] else ''} | {c} |")
    sections = [("Design decisions (standard defaults)", ("standard", "config")),
                ("Review items (standard handling applied)", ("review",)),
                ("Look up first - well-known applications (APPROVE PLAN waits for these)", ("lookup",)),
                ("Not built - most of the logic unknown, or information needed", ("blocker",)),
                ("Built with a placeholder process", ("placeholder",)),
                ("Resolved", ("resolved",))]
    for title, kinds in sections:
        rows = [i for i in d["items"] if i["kind"] in kinds]
        if not rows:
            continue
        lines += ["", f"## {title}", "", "| Id | Area | Applies to | Decision | Basis |", "|---|---|---|---|---|"]
        for i in rows:
            dec = i["decision"]
            for ov in i.get("overrides", []):
                who = ", ".join(ov["integrations"]) if ov.get("integrations") else "all"
                dec = f"**Changed ({who}):** {ov['value']}" + (f"<br>Default for the others: {i['decision']}" if ov.get("integrations") else "")
            cell = lambda s: str(s).replace("|", "/").replace("\n", " ")
            lines.append(f"| {i['id']} | {cell(i['area'])} | {cell(', '.join(i['applies_to']))} | {cell(dec)} | "
                         f"{cell(i['basis'])} |")
        special = [i for i in rows if not i["change"].endswith("<new decision> [for MAIN_x]")]
        lines += ["", "To change: `MODIFY PLAN: <id> <new decision>`, optionally `for MAIN_x` to limit it to one integration."
                  if kinds[0] == "standard" else "To change:"]
        for i in special:
            lines.append(f"- {i['id']}: `{i['change']}`")
    return "\n".join(lines) + "\n"


def effective(flow: str, cid: str, integration: str | None = None) -> str:
    d = _load_json(plan_file(flow, "considerations.json"))
    item = next((i for i in d.get("items", []) if i["id"] == cid), None)
    if not item:
        raise KeyError(f"unknown consideration {cid}")
    for ov in reversed(item.get("overrides", [])):
        if not ov.get("integrations") or (integration and integration in ov["integrations"]):
            return ov["value"]
    return item["decision"]


def set_value(flow: str, cid: str, value: str, ints: list[str] | None) -> dict:
    value = value.strip()
    if not value:
        raise ValueError("a value is required")
    ph = PLACEHOLDER_VALUE.fullmatch(value.lower())
    if cid.upper() in ("BLOCKERS", "ALL-BLOCKERS", "ALL") and ph:
        br.placeholder(flow, "all", "passthrough" if ph.group(1) and "pass" in ph.group(1) else "fail")
        br.apply_defaults(flow)
        return build(flow)
    if cid.startswith("G"):
        if ph:
            br.placeholder(flow, cid, "passthrough" if ph.group(1) and "pass" in ph.group(1) else "fail")
        elif value.lower() in ("block", "keep blocked", "keep-blocked", "blocker"):
            br.keep_blocked(flow, cid)
        elif value.lower() in ("reset", "clear", "undo"):
            br.clear(flow, cid)
        else:
            br.resolve(flow, cid, value)
        br.apply_defaults(flow)   # newly unblocked integrations get the standard handling too
        return build(flow)
    if cid == "C01":
        if value.lower() == "standalone":
            ol.save_session(folder_prefix="")
        elif re.fullmatch(r"[A-Za-z][A-Za-z0-9]{1,23}", value):
            ol.save_session(folder_prefix=value)
        else:
            raise ValueError("C01 takes a short name (2-24 letters/digits, e.g. OrderMgmt) or 'standalone'")
        return build(flow)
    if cid == "C22":
        m = re.fullmatch(r"(\d{1,3}(?:\.\d+)?)\s*%?", value)
        if not m:
            raise ValueError("C22 takes a percentage, e.g. 70%")
        br.set_threshold(flow, float(m.group(1)))
        br.apply_defaults(flow)
        return build(flow)
    if cid in ("C03", "C04"):
        raise ValueError(f"{cid} comes from the handler settings: write the Process Route ID, route key(s) and "
                         "HANDLER_PROPERTY_MAP to .env, then run handler_config.py auto and build again")
    d = _load_json(plan_file(flow, "considerations.json"))
    known = {i["id"] for i in d.get("items", [])} | {s[0] for s in STANDARD}
    if cid not in known:
        raise KeyError(f"unknown consideration {cid}")
    d.setdefault("overrides", {}).setdefault(cid, []).append({"value": value, "integrations": sorted(ints or [])})
    plan_file(flow, "considerations.json").write_text(json.dumps(d, indent=2), encoding="utf-8")
    return build(flow)


def reset(flow: str, cid: str) -> dict:
    if cid.startswith("G"):
        br.clear(flow, cid)
        br.apply_defaults(flow)
        return build(flow)
    if cid == "C22":
        br.set_threshold(flow, br.DEFAULT_UNKNOWN_THRESHOLD * 100)
        br.apply_defaults(flow)
        return build(flow)
    d = _load_json(plan_file(flow, "considerations.json"))
    d.get("overrides", {}).pop(cid, None)
    plan_file(flow, "considerations.json").write_text(json.dumps(d, indent=2), encoding="utf-8")
    return build(flow)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("build", "show"):
        sub.add_parser(c).add_argument("--flow-name", required=True)
    s = sub.add_parser("set"); s.add_argument("--flow-name", required=True); s.add_argument("--id", required=True)
    s.add_argument("--value", required=True); s.add_argument("--integration", action="append")
    sc = sub.add_parser("scope"); sc.add_argument("--flow-name", required=True); sc.add_argument("--id", required=True)
    sc.add_argument("--integration", action="append", required=True)
    r = sub.add_parser("reset"); r.add_argument("--flow-name", required=True); r.add_argument("--id", required=True)
    e = sub.add_parser("effective"); e.add_argument("--flow-name", required=True); e.add_argument("--id", required=True)
    e.add_argument("--integration")
    a = ap.parse_args()
    try:
        if a.cmd == "build":
            d = build(a.flow_name)
        elif a.cmd == "show":
            print(plan_file(a.flow_name, "considerations.md").read_text(encoding="utf-8")); return 0
        elif a.cmd == "set":
            d = set_value(a.flow_name, a.id, a.value, a.integration)
        elif a.cmd == "scope":
            br.attribute(a.flow_name, a.id, a.integration)
            br.apply_defaults(a.flow_name)
            d = build(a.flow_name)
        elif a.cmd == "reset":
            d = reset(a.flow_name, a.id)
        else:
            print(effective(a.flow_name, a.id, a.integration)); return 0
    except (KeyError, ValueError, FileNotFoundError) as ex:
        print(f"ERROR: {ex}", file=sys.stderr)
        return 1
    counts = {k: sum(1 for i in d["items"] if i["kind"] == k) for k in ("standard", "config", "review", "lookup", "blocker", "placeholder")}
    print(f"Considerations: {counts['standard'] + counts['config']} design decisions, {counts['review']} review items "
          f"handled by default, {counts['lookup']} documentation lookup(s) pending, {counts['blocker']} not-built gap(s), "
          f"{counts['placeholder']} placeholder process(es).")
    print(f"Written: {plan_file(a.flow_name, 'considerations.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
