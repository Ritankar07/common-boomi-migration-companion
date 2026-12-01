"""
handler_config.py — common ERROR handler and AUDIT handler wiring.

Many Boomi estates already have a shared error handler and a shared audit handler. This
workspace calls them through a **Process Route** component (configured in .env). When a
project has none, every process gets clearly labelled placeholder Notify shapes in the same
slots so the real handlers can be dropped in later without redesigning the process.

Resolution order (no questions; never wired to an unverified handler):
  1. .env (see .env.template "Common error / audit handlers")
  2. /migration-plan runs `auto`: a handler with a blank mode gets placeholder Notify slots (the
     standard default); a process_route handler that is incomplete or fails live verification
     also falls back to placeholder slots, with the reason recorded. The result is frozen in
     MigrationPlan/handlers.json and listed as a plan consideration; the architect changes it
     with MODIFY PLAN (update .env, re-run `auto`).
  3. /migrate and the validator read ONLY handlers.json (the approved plan), so a later .env
     edit cannot silently change an approved build.

Modes per handler (ERROR_HANDLER_MODE / AUDIT_HANDLER_MODE):
  process_route  call the existing handler via a Process Route step (IDs + route keys +
                 property contract required, verified against the live component)
  placeholder    the project has no handler: Notify placeholder shapes, tracked in the report
  (blank)        not configured -> `auto` uses placeholder slots (default)

Usage:
  python scripts/handler_config.py status
  python scripts/handler_config.py verify  --flow-name N     # pulls Process Route(s), checks keys, writes handlers.json
  python scripts/handler_config.py freeze  --flow-name N     # writes handlers.json without live verification (placeholder mode only)
  python scripts/handler_config.py auto    --flow-name N     # /migration-plan: defaults + verification + fallback, writes handlers.json
  python scripts/handler_config.py show    --flow-name N
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

import boomi_common as common

AUDIT_EVENTS = ("START", "END", "ERROR")
# Canonical metadata the handlers receive (metadata only — never the payload).
CANONICAL_FIELDS = {
    "integration_name": "Integration (MAIN_ process) name",
    "process_name": "Executing process name (Execution property)",
    "execution_id": "Boomi execution id (Execution property)",
    "correlation_id": "Business/technical correlation id",
    "status": "START | END | ERROR",
    "event_time": "Event timestamp (UTC, ISO-8601)",
    "record_count": "Document count at the audit point",
    "error_message": "Try/Catch error message (error events only)",
}
LABEL = {"START": "AUDIT START", "END": "AUDIT END", "ERROR": "AUDIT ERROR", "HANDLER": "ERROR HANDLER"}
PLACEHOLDER_TAG = "[PLACEHOLDER]"


@dataclass
class HandlerSpec:
    kind: str                      # error | audit
    mode: str = ""                 # process_route | placeholder | "" (undecided)
    process_route_id: str = ""     # bare GUID
    route_keys: dict = field(default_factory=dict)   # event -> key
    return_paths: list = field(default_factory=list)  # [{"id","label"}] from the live component
    verified: bool = False
    notes: list = field(default_factory=list)
    defaulted: bool = False        # True when `auto` chose placeholder slots instead of a configured handler


@dataclass
class HandlerConfig:
    error: HandlerSpec
    audit: HandlerSpec
    property_map: dict = field(default_factory=dict)  # canonical -> {"scope": dpp|ddp, "name": X}
    correlation_source: str = "execution_id"          # execution_id | ddp:NAME | dpp:NAME
    wait: bool = True
    audit_abort: bool = False
    error_abort: bool = False

    def problems(self) -> list[str]:
        """Everything that still has to be answered before a build may start."""
        out = []
        for h in (self.error, self.audit):
            if h.mode not in ("process_route", "placeholder"):
                out.append(f"{h.kind.upper()}_HANDLER_MODE is not set — does the project have a common {h.kind} handler "
                           f"(give its Process Route component ID and route key) or none (placeholder Notify shapes)?")
                continue
            if h.mode == "process_route":
                if not h.process_route_id:
                    out.append(f"{h.kind.upper()}_HANDLER_PROCESS_ROUTE_ID is empty.")
                need = AUDIT_EVENTS if h.kind == "audit" else ("ERROR",)
                for ev in need:
                    if not h.route_keys.get(ev):
                        out.append(f"Route key for the {h.kind} handler ({ev}) is not set.")
        if any(h.mode == "process_route" for h in (self.error, self.audit)):
            if not self.property_map:
                out.append("HANDLER_PROPERTY_MAP is empty — which dynamic process/document properties do the handlers read "
                           "(integration name, process name, execution id, correlation id, status, event time, record count, error message)?")
            if self.error.mode == "process_route" and "error_message" not in self.property_map:
                out.append("HANDLER_PROPERTY_MAP has no error_message entry — how does the error handler receive the error text?")
        return out


def _bool(v: str, default: bool) -> bool:
    v = (v or "").strip().lower()
    return default if not v else v in ("1", "true", "yes", "y")


def _parse_property_map(raw: str) -> tuple[dict, list[str]]:
    out, errs = {}, []
    for part in [p.strip() for p in (raw or "").replace("\n", ";").split(";") if p.strip()]:
        if "=" not in part:
            errs.append(f"HANDLER_PROPERTY_MAP entry '{part}' must be canonical=dpp:NAME or canonical=ddp:NAME")
            continue
        k, v = (x.strip() for x in part.split("=", 1))
        if k not in CANONICAL_FIELDS:
            errs.append(f"HANDLER_PROPERTY_MAP key '{k}' is not one of {', '.join(CANONICAL_FIELDS)}")
            continue
        scope, _, name = v.partition(":")
        if scope.lower() not in ("dpp", "ddp") or not name:
            errs.append(f"HANDLER_PROPERTY_MAP value '{v}' must be dpp:NAME or ddp:NAME")
            continue
        out[k] = {"scope": scope.lower(), "name": name.strip()}
    return out, errs


def from_env() -> tuple[HandlerConfig, list[str]]:
    cfg = _soft_env()
    errs: list[str] = []
    g = lambda k: (cfg.get(k) or "").strip()
    single = g("AUDIT_HANDLER_ROUTE_KEY")
    audit_keys = {ev: g(f"AUDIT_HANDLER_ROUTE_KEY_{ev}") or single for ev in AUDIT_EVENTS}
    pmap, perr = _parse_property_map(g("HANDLER_PROPERTY_MAP"))
    errs += perr
    hc = HandlerConfig(
        error=HandlerSpec("error", g("ERROR_HANDLER_MODE").lower(), g("ERROR_HANDLER_PROCESS_ROUTE_ID").replace("resource::rout:", ""),
                          {"ERROR": g("ERROR_HANDLER_ROUTE_KEY")}),
        audit=HandlerSpec("audit", g("AUDIT_HANDLER_MODE").lower(), g("AUDIT_HANDLER_PROCESS_ROUTE_ID").replace("resource::rout:", ""),
                          audit_keys),
        property_map=pmap,
        correlation_source=g("CORRELATION_ID_SOURCE") or "execution_id",
        wait=_bool(g("HANDLER_WAIT"), True),
        audit_abort=_bool(g("AUDIT_HANDLER_ABORT_ON_FAILURE"), False),
        error_abort=_bool(g("ERROR_HANDLER_ABORT_ON_FAILURE"), False),
    )
    cs = hc.correlation_source
    if cs != "execution_id" and not (cs.startswith(("ddp:", "dpp:")) and len(cs) > 4):
        errs.append(f"CORRELATION_ID_SOURCE '{cs}' must be execution_id, ddp:NAME or dpp:NAME")
    return hc, errs


def _soft_env() -> dict:
    """Read handler settings from the environment (boomi_common loads .env) without requiring
    Boomi credentials, so `status` works offline. Inline ' # comments' are stripped."""
    import os
    return {k: v.split(" #", 1)[0].strip() for k, v in os.environ.items()}


# ---------------- live verification ----------------
def _parse_route_component(xml_bytes: bytes) -> dict:
    from lxml import etree
    root = etree.fromstring(xml_bytes)
    local = lambda e: etree.QName(e).localname
    pr = next((e for e in root.iter() if isinstance(e.tag, str) and local(e) == "ProcessRoute"), None)
    if pr is None:
        raise ValueError("component is not a Process Route (no <ProcessRoute> element)")
    rps = [{"id": e.get("id"), "label": e.get("label", "")} for e in pr if isinstance(e.tag, str) and local(e) == "returnPath"]
    keys = [e.get("key") for e in pr if isinstance(e.tag, str) and local(e) == "processEntry"]
    return {"return_paths": rps, "keys": keys, "passthrough": pr.get("startShapeType") == "passthrough"}


def verify(hc: HandlerConfig) -> list[str]:
    """Pull each configured Process Route and check the route keys exist. Returns problems."""
    import boomi_pull
    problems = []
    for h in (hc.error, hc.audit):
        if h.mode != "process_route" or not h.process_route_id:
            continue
        try:
            info = _parse_route_component(boomi_pull.pull_component(h.process_route_id))
        except Exception as e:  # noqa: BLE001
            problems.append(f"{h.kind} handler Process Route {h.process_route_id} could not be read from Boomi: {e}")
            continue
        h.return_paths = info["return_paths"]
        missing = sorted({k for k in h.route_keys.values() if k and k not in info["keys"]})
        if missing:
            problems.append(f"{h.kind} handler Process Route has no processEntry for key(s) {', '.join(missing)} "
                            f"(available: {', '.join(info['keys']) or 'none'}).")
        else:
            h.verified = True
        if info["passthrough"]:
            h.notes.append("Process Route is passthrough: documents sharing a route key are grouped into one subprocess call.")
    return problems


def auto(flow_name: str) -> tuple[HandlerConfig, list[str]]:
    """Resolve the handler configuration without asking. Returns (config, considerations)."""
    hc, errs = from_env()
    lines: list[str] = []

    def fallback(h: HandlerSpec, why: str) -> None:
        h.mode, h.defaulted, h.verified = "placeholder", True, False
        h.process_route_id, h.route_keys, h.return_paths = "", {}, []
        h.notes.append(why)
        lines.append(f"{h.kind} handler: placeholder Notify slots ({why})")

    for h in (hc.error, hc.audit):
        if h.mode not in ("process_route", "placeholder"):
            fallback(h, "no common handler configured in .env" if not h.mode
                     else f"unknown mode '{h.mode}' in .env")
    if errs and any(h.mode == "process_route" for h in (hc.error, hc.audit)):
        for h in (hc.error, hc.audit):
            if h.mode == "process_route":
                fallback(h, "handler settings invalid: " + "; ".join(errs))
    for h in (hc.error, hc.audit):
        if h.mode == "process_route":
            def concerns(p: str) -> bool:
                if "error_message" in p:
                    return h.kind == "error"
                return (p.startswith(f"{h.kind.upper()}_HANDLER") or f"the {h.kind} handler" in p
                        or p.startswith("HANDLER_PROPERTY_MAP"))
            mine = [p for p in hc.problems() if concerns(p)]
            if mine:
                fallback(h, "configuration incomplete: " + " ".join(mine))
    if any(h.mode == "process_route" for h in (hc.error, hc.audit)):
        for prob in verify(hc):
            for h in (hc.error, hc.audit):
                if h.mode == "process_route" and prob.startswith(h.kind):
                    fallback(h, "could not be verified in Boomi: " + prob)
    for h in (hc.error, hc.audit):
        if h.mode == "process_route":
            lines.append(f"{h.kind} handler: Process Route {h.process_route_id} (verified), keys {h.route_keys}")
        elif not h.defaulted:
            lines.append(f"{h.kind} handler: placeholder Notify slots (set in .env)")
    save(flow_name, hc)
    return hc, lines


# ---------------- persistence ----------------
def plan_path(flow_name: str) -> Path:
    return common.component_type_dir(flow_name, "plan") / "handlers.json"


def save(flow_name: str, hc: HandlerConfig) -> Path:
    p = plan_path(flow_name)
    p.write_text(json.dumps(asdict(hc), indent=2), encoding="utf-8")
    return p


def load(flow_name: str) -> HandlerConfig:
    p = plan_path(flow_name)
    if not p.exists():
        raise FileNotFoundError(f"{p} not found — /migration-plan must resolve and freeze the handler configuration first.")
    d = json.loads(p.read_text(encoding="utf-8"))
    return HandlerConfig(error=HandlerSpec(**d["error"]), audit=HandlerSpec(**d["audit"]),
                         **{k: v for k, v in d.items() if k not in ("error", "audit")})


# ---------------- XML fragments ----------------
def _pv(key: int, inner: str, vt: str) -> str:
    return f'<parametervalue key="{key}" usesEncryption="false" valueType="{vt}">{inner}</parametervalue>'


def _source(field_: str, hc: HandlerConfig, event: str, integration: str) -> str:
    if field_ == "integration_name":
        return _pv(0, f'<staticparameter staticproperty="{escape(integration)}"/>', "static")
    if field_ == "process_name":
        return _pv(0, '<executionparameter executionproperty="Process Name"/>', "execution")
    if field_ == "execution_id":
        return _pv(0, '<executionparameter executionproperty="Execution Id"/>', "execution")
    if field_ == "status":
        return _pv(0, f'<staticparameter staticproperty="{event}"/>', "static")
    if field_ == "event_time":
        return _pv(0, '<dateparameter dateparametertype="current" datetimemask="yyyy-MM-dd\'T\'HH:mm:ss.SSSZ"/>', "date")
    if field_ == "record_count":
        return _pv(0, '<executionparameter executionproperty="Document Count"/>', "execution")
    if field_ == "error_message":
        return _pv(0, '<trackparameter defaultValue="" propertyId="meta.base.catcherrorsmessage" propertyName="Base - Try/Catch Message"/>', "track")
    if field_ == "correlation_id":
        cs = hc.correlation_source
        if cs == "execution_id":
            return _pv(0, '<executionparameter executionproperty="Execution Id"/>', "execution")
        scope, name = cs.split(":", 1)
        if scope == "dpp":
            return _pv(0, f'<processparameter processproperty="{escape(name)}" processpropertydefaultvalue=""/>', "process")
        return _pv(0, f'<trackparameter defaultValue="" propertyId="dynamicdocument.{escape(name)}"/>', "track")
    raise KeyError(field_)


def _set_props_shape(n: int, x: float, y: float, label: str, fields: list[str], hc: HandlerConfig,
                     event: str, integration: str, nxt: str) -> str:
    props = []
    for f in fields:
        tgt = hc.property_map[f]
        pid = f"process.{tgt['name']}" if tgt["scope"] == "dpp" else f"dynamicdocument.{tgt['name']}"
        disp = ("Dynamic Process Property - " if tgt["scope"] == "dpp" else "Dynamic Document Property - ") + tgt["name"]
        props.append(
            f'<documentproperty defaultValue="" isDynamicCredential="false" isTradingPartner="false" name="{escape(disp)}" '
            f'persist="false" propertyId="{escape(pid)}" shouldEncrypt="false"><sourcevalues>'
            f'{_source(f, hc, event, integration)}</sourcevalues></documentproperty>')
    return (f'<shape image="documentproperties_icon" name="shape{n}" shapetype="documentproperties" userlabel="{escape(label)}" x="{x}" y="{y}">'
            f'<configuration><documentproperties>{"".join(props)}</documentproperties></configuration>'
            f'<dragpoints><dragpoint name="shape{n}.dragpoint1" toShape="{nxt}" x="{x + 160}" y="{y + 8}"/></dragpoints></shape>')


def _stop(n: int, x: float, y: float) -> str:
    return (f'<shape image="stop_icon" name="shape{n}" shapetype="stop" userlabel="" x="{x}" y="{y}">'
            f'<configuration><stop continue="true"/></configuration><dragpoints/></shape>')


def render_handler_block(hc: HandlerConfig, slot: str, integration: str, start_n: int, x: float, y: float) -> tuple[list[str], str, int]:
    """Shapes for one handler slot, to be placed on its OWN Branch path (so the handler's
    returned documents can never replace the business document).

    slot: START | END | ERROR (audit events) or HANDLER (error handler on the catch path)
    Returns (shape_xml_list, entry_shape_name, next_free_shape_number).
    """
    is_error = slot == "HANDLER"
    h = hc.error if is_error else hc.audit
    shapes: list[str] = []
    n = start_n
    entry = f"shape{n}"
    label = LABEL[slot]
    if h.mode == "placeholder":
        fields = ["integration_name", "process_name", "execution_id", "status", "event_time", "record_count"]
        if slot in ("ERROR", "HANDLER"):
            fields.append("error_message")
        msg = f"{PLACEHOLDER_TAG} {label} — replace with the common {'error' if is_error else 'audit'} handler. " + \
              " | ".join(f"{f}={{{i + 1}}}" for i, f in enumerate(fields))
        params = "".join(_source(f, hc, "ERROR" if is_error else slot, integration).replace('key="0"', f'key="{i}"', 1)
                         for i, f in enumerate(fields))
        level = "ERROR" if slot in ("ERROR", "HANDLER") else "INFO"
        shapes.append(
            f'<shape image="notify_icon" name="shape{n}" shapetype="notify" userlabel="{escape(PLACEHOLDER_TAG + " " + label)}" x="{x}" y="{y}">'
            f'<configuration><notify disableEvent="true" enableUserLog="false" perExecution="false" title="">'
            f'<notifyMessage>{escape(msg)}</notifyMessage><notifyMessageLevel>{level}</notifyMessageLevel>'
            f'<notifyParameters>{params}</notifyParameters></notify></configuration>'
            f'<dragpoints><dragpoint name="shape{n}.dragpoint1" toShape="shape{n + 1}" x="{x + 160}" y="{y + 8}"/></dragpoints></shape>')
        shapes.append(_stop(n + 1, x + 192, y))
        return shapes, entry, n + 2
    if h.mode != "process_route":
        raise ValueError(f"{h.kind} handler mode is '{h.mode}' — resolve it in /migration-plan before building.")

    event = "ERROR" if is_error else slot
    fields = [f for f in ("integration_name", "process_name", "execution_id", "correlation_id", "status", "event_time", "record_count")
              if f in hc.property_map]
    if slot in ("ERROR", "HANDLER") and "error_message" in hc.property_map:
        fields.append("error_message")
    shapes.append(_set_props_shape(n, x, y, f"{label} — set handler properties", fields, hc, event, integration, f"shape{n + 1}"))
    n += 1
    key = h.route_keys["ERROR" if is_error else slot]
    route_n = n
    stops = []
    rp_xml, dp_xml = [], []
    next_n = n + 1
    for i, rp in enumerate(h.return_paths, 1):
        rp_xml.append(f'<returnpaths childShapeName="{escape(rp["id"])}" returnLabel="{escape(rp["label"])}"/>')
        dp_xml.append(f'<dragpoint identifier="{escape(rp["id"])}" name="shape{route_n}.dragpoint{i}" text="{escape(rp["label"])}" '
                      f'toShape="shape{next_n}" x="{x + 352}" y="{y + 80 * i}"/>')
        stops.append(_stop(next_n, x + 384, y + 80 * i)); next_n += 1
    dp_xml.append(f'<dragpoint identifier="default" name="shape{route_n}.dragpoint{len(h.return_paths) + 1}" text="Default" '
                  f'toShape="shape{next_n}" x="{x + 352}" y="{y}"/>')
    stops.append(_stop(next_n, x + 384, y)); next_n += 1
    abort = hc.error_abort if is_error else hc.audit_abort
    shapes.append(
        f'<shape image="processroute_icon" name="shape{route_n}" shapetype="processroute" userlabel="{escape(label)}" x="{x + 192}" y="{y}">'
        f'<configuration><processroutecall abort="{str(abort).lower()}" processRouteId="resource::rout:{h.process_route_id}" '
        f'processRouteName="{escape(h.kind.title())} Handler Route" routeType="processroute" wait="{str(hc.wait).lower()}">'
        f'<returnpaths>{"".join(rp_xml)}</returnpaths>'
        f'{_pv(0, f"<staticparameter staticproperty={chr(34)}{escape(key)}{chr(34)}/>", "static").replace("<parametervalue", "<routeParameter", 1).replace("</parametervalue>", "</routeParameter>")}'
        f'</processroutecall></configuration><dragpoints>{"".join(dp_xml)}</dragpoints></shape>')
    shapes += stops
    return shapes, entry, next_n


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    for c in ("verify", "freeze", "show", "auto"):
        s = sub.add_parser(c)
        s.add_argument("--flow-name", required=True)
    a = ap.parse_args()

    if a.cmd == "show":
        print(json.dumps(asdict(load(a.flow_name)), indent=2)); return 0
    if a.cmd == "auto":
        _, lines = auto(a.flow_name)
        for ln in lines:
            print(f"  - {ln}")
        print(f"Handler configuration frozen: {plan_path(a.flow_name)}")
        return 0
    hc, errs = from_env()
    probs = errs + hc.problems()
    if a.cmd == "status":
        print(f"Error handler: mode={hc.error.mode or '(not set)'} route={hc.error.process_route_id or '-'} key={hc.error.route_keys.get('ERROR') or '-'}")
        print(f"Audit handler: mode={hc.audit.mode or '(not set)'} route={hc.audit.process_route_id or '-'} keys={hc.audit.route_keys}")
        print(f"Property contract: {', '.join(f'{k}={v['scope']}:{v['name']}' for k, v in hc.property_map.items()) or '(not set)'}")
        for p in probs:
            print(f"  ! {p}")
        return 1 if probs else 0
    if probs:
        print("Handler configuration is incomplete — update .env and re-run (or use `auto`, which falls back to placeholder slots):")
        for p in probs:
            print(f"  ! {p}")
        return 1
    if a.cmd == "verify":
        vp = verify(hc)
        if vp:
            for p in vp:
                print(f"  ! {p}")
            return 1
    elif any(h.mode == "process_route" for h in (hc.error, hc.audit)):
        print("freeze is only for placeholder mode — Process Route handlers must be verified (use verify).")
        return 1
    print(f"Handler configuration frozen: {save(a.flow_name, hc)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
