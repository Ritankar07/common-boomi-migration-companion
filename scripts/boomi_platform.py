"""
boomi_platform.py — Boomi Platform API operations that replace manual work in the Boomi UI.

Nothing in the migration flow asks the architect to open the AtomSphere UI to test, read
Process Reporting, check a deployment, set environment extensions or set a schedule. Each of
those is an AtomSphere Platform API call here (the same calls the official Boomi Companion's
bash tools make: boomi-test-execute.sh, boomi-execution-query.sh, boomi-schedule.sh), in plain
Python, so it runs in Windows Command Prompt.

Subcommands (all read .env through boomi_common; credentials are never printed or written):

  atoms        --env stg|prod
      Runtimes attached to the environment (EnvironmentAtomAttachment + Atom): id, name, status.

  deployments  (--component-id <id> | --flow-name <f> --component <name>) --env stg|prod
      Active deployments of a component (DeployedPackage query). Exit 1 when not deployed.
      Used by /deploy to verify a deployment and the handler Process Route prerequisite.

  execute      (--process-id <id> | --flow-name <f> --process <name>) [--atom-id <id>]
               [--property NAME=VALUE ...] [--wait 300] [--logs] [--expect TEXT ...]
      Runs a deployed process on the test runtime (ExecutionRequest), waits for the execution
      record (ExecutionRecord/async), optionally downloads the process log (ProcessLog) and
      checks it for expected text (e.g. AUDIT START). Refused on a runtime attached to the PROD
      environment. ExecutionRequest cannot inject a document: processes that need inbound data
      are tested through their listener (api-test) or the official isolation harness.

  executions   [--process-id <id> | --flow-name <f> --process <name>] [--status ERROR]
               [--since 2026-12-01T00:00:00Z] [--limit 10]
      Execution records (ExecutionRecord query), newest first. Replaces Process Reporting.

  logs         --execution-id <id> [--flow-name <f>] [--level ALL|SEVERE|WARNING|INFO]
      Downloads the process log zip (ProcessLog), extracts the .log, saves it to
      migration-output/<f>/logs/ and prints it. Parent logs include subprocess output.

  api-test     --folder <TestCases/<Interface>_API_<Verb>_<Resource>> --env stg [--flow-name <f>]
      Calls the deployed API on the shared web server with every case in test-data-*.json,
      checks expected_status and expected_fields, then fetches the execution record for the
      run. Server URL and credentials come from .env (BOOMI_SHARED_SERVER_URL_STG,
      BOOMI_SHARED_SERVER_USER, BOOMI_SHARED_SERVER_TOKEN). STG only.

  extensions   get       --env stg|prod
               template  --flow-name <f> --env stg|prod
               apply     --flow-name <f> --env stg|prod [--apply] [--confirm-prod]
      Environment extensions through the EnvironmentExtensions API instead of the UI.
      `template` writes migration-output/<f>/properties/extension-values.<env>.json from the
      placeholder registry. Non-secret values are typed into that file; a secret entry names a
      .env key instead ("env": "EXT_ORDERS_DB_PASSWORD") and is read only at call time.
      `apply` is a dry run unless --apply; PROD also needs --confirm-prod. Fields that the
      deployed process does not declare as extensions are reported, not forced.

  schedule     get --process-id <id> [--atom-id <id>]
               set --process-id <id> [--atom-id <id>] (--every-minutes N | --cron "m h dom mon dow")
                   [--apply]
               off --process-id <id> [--atom-id <id>] [--apply]
      Process schedules (ProcessSchedules, ProcessScheduleStatus). Dry run unless --apply.

Exit codes: 0 ok, 1 a check failed / not found / refused, 2 configuration or API error.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import io
import json
import os
import re
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

import boomi_common as common

SECRET_KINDS = {"PASSWORD", "API_KEY", "TOKEN", "CONNECTION_SECRET"}
SECRET_FIELD = re.compile(r"pass(word)?|secret|token|api[_-]?key|private[_-]?key|credential", re.I)
TERMINAL = {"COMPLETE", "COMPLETE_WARN", "ERROR", "ABORTED", "DISCARDED"}


class PlatformError(RuntimeError):
    pass


class Refused(PlatformError):
    """A safety rule stopped the call (PROD runtime, PROD without confirmation)."""


# ----------------------------------------------------------------------------- client
class Platform:
    """Thin JSON client for the AtomSphere Platform API (v1). Never logs headers or bodies
    that may carry a value."""

    def __init__(self, config: dict | None = None, session: requests.Session | None = None):
        self.config = config or common.load_config()
        self.base = f"{common.api_base_url(self.config)}/api/rest/v1/{self.config['BOOMI_ACCOUNT_ID']}"
        h = common.auth_headers(self.config)
        h["Content-Type"] = "application/json"
        h["Accept"] = "application/json"
        self._headers = h
        self.http = session or requests.Session()

    def _call(self, method: str, path: str, body: dict | None = None, ok=(200,), url: str | None = None,
              accept: str | None = None):
        headers = dict(self._headers)
        if accept:
            headers["Accept"] = accept
        try:
            resp = self.http.request(method, url or f"{self.base}/{path}", headers=headers,
                                     data=json.dumps(body) if body is not None else None, timeout=60)
        except requests.RequestException as e:
            raise PlatformError(f"{method} {path or 'download'}: {e.__class__.__name__}") from None
        if resp.status_code not in ok:
            msg = ""
            try:
                msg = resp.json().get("message", "")
            except ValueError:
                msg = resp.text[:200]
            raise PlatformError(f"{method} {path or 'download'} returned HTTP {resp.status_code} {msg}".strip())
        return resp

    def get(self, path, **kw):
        return self._call("GET", path, **kw)

    def post(self, path, body, **kw):
        return self._call("POST", path, body, **kw)

    def query_more(self, obj: str, token: str) -> dict:
        headers = {**self._headers, "Content-Type": "text/plain"}
        try:
            resp = self.http.post(f"{self.base}/{obj}/queryMore", headers=headers, data=token, timeout=60)
        except requests.RequestException as e:
            raise PlatformError(f"POST {obj}/queryMore: {e.__class__.__name__}") from None
        if resp.status_code != 200:
            raise PlatformError(f"POST {obj}/queryMore returned HTTP {resp.status_code}")
        return resp.json()

    def query(self, obj: str, expressions: list[dict], sort: tuple[str, str] | None = None,
              limit: int = 100) -> list[dict]:
        """<obj>/query with an AND of EQUALS / GREATER_THAN_OR_EQUAL expressions, following
        queryMore until `limit` results."""
        if len(expressions) == 1:
            expr = expressions[0]
        else:
            expr = {"operator": "and", "nestedExpression": expressions}
        body: dict = {"QueryFilter": {"expression": expr}}
        if sort:
            body["QuerySort"] = {"sortField": [{"fieldName": sort[0], "sortOrder": sort[1]}]}
        out: list[dict] = []
        r = self.post(f"{obj}/query", body).json()
        while True:
            out.extend(r.get("result", []) or [])
            token = r.get("queryToken")
            if not token or len(out) >= limit:
                break
            r = self.query_more(obj, token)
        return out[:limit]


def eq(prop: str, value: str) -> dict:
    return {"operator": "EQUALS", "property": prop, "argument": [value]}


def env_id(config: dict, env: str) -> str:
    key = f"BOOMI_ENVIRONMENT_ID_{env.upper()}"
    v = config.get(key) or os.environ.get(key)
    if not v:
        raise common.ConfigError(f"{key} is empty in .env")
    return v


def component_id(args) -> str:
    """--component-id / --process-id, or a name from the interface's component registry."""
    cid = getattr(args, "component_id", None) or getattr(args, "process_id", None)
    if cid:
        return cid
    name = getattr(args, "component", None) or getattr(args, "process", None)
    flow = getattr(args, "flow_name", None)
    if not (name and flow):
        raise common.ConfigError("give an id, or --flow-name with the component name")
    import component_registry as reg
    cid = reg.get_component_id(flow, name)
    if not cid:
        raise common.ConfigError(f"{name} has no componentId in {flow}'s component registry (not pushed yet?)")
    return cid


def mask(value: str) -> str:
    return common.redact(value) if value else ""


# ----------------------------------------------------------------------------- atoms
def atoms(p: Platform, environment_id: str) -> list[dict]:
    out = []
    for a in p.query("EnvironmentAtomAttachment", [eq("environmentId", environment_id)]):
        aid = a.get("atomId")
        info = {"atomId": aid, "name": "", "status": "", "type": ""}
        try:
            atom = p.get(f"Atom/{aid}").json()
            info.update(name=atom.get("name", ""), status=atom.get("status", ""), type=atom.get("type", ""))
        except PlatformError:
            pass
        out.append(info)
    return out


def atom_environments(p: Platform, atom_id: str) -> set[str]:
    return {a.get("environmentId") for a in p.query("EnvironmentAtomAttachment", [eq("atomId", atom_id)])}


# ----------------------------------------------------------------------------- deployments
def deployments(p: Platform, cid: str, environment_id: str) -> list[dict]:
    rows = p.query("DeployedPackage", [eq("componentId", cid), eq("environmentId", environment_id), eq("active", "true")])
    return [{"deploymentId": r.get("deploymentId"), "packageVersion": r.get("packageVersion"),
             "componentVersion": r.get("componentVersion"), "deployedDate": r.get("deployedDate"),
             "deployedBy": r.get("deployedBy"), "active": r.get("active")} for r in rows]


# ----------------------------------------------------------------------------- executions
def execute(p: Platform, process_id: str, atom_id: str, properties: dict[str, str], wait: int) -> dict:
    prod = p.config.get("BOOMI_ENVIRONMENT_ID_PROD") or os.environ.get("BOOMI_ENVIRONMENT_ID_PROD")
    if prod and prod in atom_environments(p, atom_id):
        raise Refused("refused: the runtime is attached to the PROD environment. Tests run on STG / the test runtime only.")
    body: dict = {"@type": "ExecutionRequest", "atomId": atom_id, "processId": process_id}
    if properties:
        body["ProcessProperties"] = {"@type": "ExecutionRequestProcessProperties", "ProcessProperty": [
            {"@type": "", "Name": k, "Value": v} for k, v in properties.items()]}
    req = p.post("ExecutionRequest", body).json()
    request_id = req.get("requestId")
    if not request_id:
        raise PlatformError("ExecutionRequest returned no requestId")
    record = wait_record(p, request_id, wait)
    return {"requestId": request_id, **(record or {"status": "NOT_STARTED_WITHIN_WAIT"})}


def wait_record(p: Platform, request_id: str, wait: int) -> dict | None:
    """Poll ExecutionRecord/async/<requestId> until the execution reaches a final status."""
    deadline = time.time() + wait
    delay = 2.0
    record = None
    while time.time() < deadline:
        r = p.get(f"ExecutionRecord/async/{request_id}", ok=(200, 202))
        if r.status_code == 200:
            res = (r.json().get("result") or [])
            if res:
                record = res[0]
                if record.get("status") in TERMINAL:
                    return record
        time.sleep(delay)
        delay = min(delay * 1.5, 10)
    return record


def executions(p: Platform, process_id: str | None, status: str | None, since: str | None, limit: int) -> list[dict]:
    expr = []
    if process_id:
        expr.append(eq("processId", process_id))
    if status:
        expr.append(eq("status", status.upper()))
    if since:
        expr.append({"operator": "GREATER_THAN_OR_EQUAL", "property": "executionTime", "argument": [since]})
    if not expr:
        since = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        expr.append({"operator": "GREATER_THAN_OR_EQUAL", "property": "executionTime", "argument": [since]})
    rows = p.query("ExecutionRecord", expr, sort=("executionTime", "DESC"), limit=limit)
    keep = ("executionId", "executionTime", "status", "executionType", "processName", "atomName",
            "inboundDocumentCount", "outboundDocumentCount", "outboundErrorDocumentCount", "executionDuration", "message")
    return [{k: r.get(k) for k in keep if k in r} for r in rows]


def process_log(p: Platform, execution_id: str, level: str = "ALL", wait: int = 120) -> str:
    """ProcessLog returns a download URL; the zip is ready when the URL answers 200."""
    meta = p.post("ProcessLog", {"executionId": execution_id, "logLevel": level}, ok=(200, 202)).json()
    url = meta.get("url")
    if not url:
        raise PlatformError(f"ProcessLog gave no download URL ({meta.get('message', '')})")
    deadline = time.time() + wait
    while time.time() < deadline:
        r = p._call("GET", "", url=url, ok=(200, 202, 204), accept="application/zip")
        if r.status_code == 200 and r.content:
            try:
                with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                    names = [n for n in z.namelist() if not n.endswith("/")]
                    return "\n".join(z.read(n).decode("utf-8", "replace") for n in names)
            except zipfile.BadZipFile:
                return r.content.decode("utf-8", "replace")
        if r.status_code == 204:
            return ""
        time.sleep(3)
    raise PlatformError("process log not ready within the wait time; run `logs` again")


def save_log(flow: str | None, execution_id: str, text: str) -> Path | None:
    if not (flow and common.output_exists(flow)):
        return None
    d = common.flow_output_dir(flow) / "logs"
    d.mkdir(exist_ok=True)
    f = d / f"execution-{common.safe_name(execution_id)}.log"
    f.write_text(text, encoding="utf-8")
    return f


def check_expect(text: str, expect: list[str]) -> list[dict]:
    return [{"expect": e, "found": e.lower() in text.lower()} for e in expect]


# ----------------------------------------------------------------------------- api tests
def api_test(p: Platform, folder: Path, env: str, wait_record_s: int = 60) -> dict:
    if env != "stg":
        raise Refused("refused: api-test runs against STG only")
    base = os.environ.get("BOOMI_SHARED_SERVER_URL_STG", "").rstrip("/")
    user = os.environ.get("BOOMI_SHARED_SERVER_USER", "")
    token = os.environ.get("BOOMI_SHARED_SERVER_TOKEN", "")
    if not base:
        raise common.ConfigError("BOOMI_SHARED_SERVER_URL_STG is empty in .env")
    api = json.loads((folder / "api.json").read_text(encoding="utf-8"))
    method = api["method"].upper()
    path = api.get("boomi_path") or api["path"]
    cases = []
    for kind in ("positive", "negative", "edge"):
        f = folder / f"test-data-{kind}.json"
        if f.exists():
            data = json.loads(f.read_text(encoding="utf-8"))
            for tc in (data if isinstance(data, list) else data.get("tests", [])):
                cases.append((kind, tc))
    if not cases:
        raise PlatformError(f"no test data in {folder}")
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    results = []
    for kind, tc in cases:
        url = base + tc.get("path_override", path)
        headers = {"Content-Type": "application/json", "Accept": "application/json", **(tc.get("extra_headers") or {})}
        auth = (user, token) if user and token else None
        t0 = time.time()
        try:
            r = requests.request(method, url, params=tc.get("query_params") or None, headers=headers, auth=auth,
                                 data=json.dumps(tc["request_body"]) if tc.get("request_body") is not None else None,
                                 timeout=120)
            status, body = r.status_code, r.text
        except requests.RequestException as e:
            status, body = None, f"{e.__class__.__name__}"
        ms = int((time.time() - t0) * 1000)
        expected = tc.get("expected_status")
        missing = []
        if status and 200 <= status < 300 and tc.get("expected_fields"):
            try:
                js = json.loads(body)
                for fld in tc["expected_fields"]:
                    cur = js
                    for part in str(fld).split("."):
                        cur = cur.get(part) if isinstance(cur, dict) else None
                    if cur is None:
                        missing.append(fld)
            except ValueError:
                missing = list(tc["expected_fields"])
        ok = status == expected and not missing
        results.append({"id": tc.get("id"), "kind": kind, "description": tc.get("description", ""),
                        "expected_status": expected, "status": status, "ms": ms,
                        "missing_fields": missing, "result": "PASS" if ok else "FAIL"})
    # The executions those calls produced (listener executions are recorded like any other).
    recs = []
    pid = api.get("process_id")
    if pid:
        time.sleep(min(wait_record_s, 15))
        recs = executions(p, pid, None, started, 50)
    return {"folder": str(folder), "method": method, "path": path, "started": started,
            "passed": sum(r["result"] == "PASS" for r in results), "failed": sum(r["result"] == "FAIL" for r in results),
            "cases": results, "executions": recs}


# ----------------------------------------------------------------------------- extensions
def values_file(flow: str, env: str) -> Path:
    return common.flow_output_dir(flow, ensure=True) / "properties" / f"extension-values.{env}.json"


def extension_template(flow: str, env: str) -> Path:
    import placeholder_registry as preg
    import component_registry as reg
    f = values_file(flow, env)
    existing = {}
    if f.exists():
        for e in json.loads(f.read_text(encoding="utf-8")).get("values", []):
            existing[(e["component"], e["field"])] = e
    rows = []
    for ph in preg.load(flow):
        if ph["kind"] in ("PLACEHOLDER_PROCESS", "AUDIT_HANDLER", "ERROR_HANDLER", "CONNECTOR"):
            continue  # logic, not a value: never an extension
        key = (ph["component"], ph["field"])
        if key in existing:
            rows.append(existing[key])
            continue
        secret = ph["kind"] in SECRET_KINDS or bool(SECRET_FIELD.search(ph["field"]))
        row = {"component": ph["component"], "component_id": reg.get_component_id(flow, ph["component"]) or "",
               "field": ph["field"], "kind": ph["kind"], "secret": secret}
        if secret:
            row["env"] = "EXT_" + common.safe_name(f"{ph['component']}_{ph['field']}").upper()
        else:
            row["value"] = ""
        rows.append(row)
    f.write_text(json.dumps({"environment": env, "note": (
        "Type non-secret values in 'value'. Secret rows never hold a value: put the value in .env under the "
        "key named in 'env'. Then: python scripts/boomi_platform.py extensions apply --flow-name "
        f"{flow} --env {env}"), "values": rows}, indent=2), encoding="utf-8")
    return f


def _resolve_value(row: dict) -> tuple[str | None, str]:
    if row.get("secret") or "env" in row:
        if row.get("value"):
            return None, "a secret row holds a literal value: move it to .env and name the key in 'env'"
        key = row.get("env", "")
        v = os.environ.get(key, "")
        return (v or None), ("" if v else f".env key {key} is empty")
    v = row.get("value", "")
    if not v or v.startswith("<PLACEHOLDER_"):
        return None, "no value yet"
    return v, ""


def extensions_apply(p: Platform, flow: str, env: str, apply: bool) -> dict:
    eid = env_id(p.config, env)
    rows = json.loads(values_file(flow, env).read_text(encoding="utf-8"))["values"]
    current = p.get(f"EnvironmentExtensions/{eid}").json()
    conns = {c.get("id"): c for c in (current.get("connections", {}) or {}).get("connection", []) or []}
    conns.update({c.get("name"): c for c in list(conns.values())})
    props = {pp.get("id"): pp for pp in (current.get("processProperties", {}) or {}).get("ProcessProperty", []) or []}
    props.update({pp.get("name"): pp for pp in list(props.values())})
    upd_conn: dict[str, dict] = {}
    upd_prop: dict[str, dict] = {}
    report = []
    for row in rows:
        value, why = _resolve_value(row)
        shown = "****" if row.get("secret") or "env" in row else (value or "")
        line = {"component": row["component"], "field": row["field"], "value": shown}
        if value is None:
            report.append({**line, "action": "skipped", "reason": why})
            continue
        target = conns.get(row.get("component_id")) or conns.get(row["component"])
        if target and any(f.get("id") == row["field"] for f in target.get("field", []) or []):
            c = upd_conn.setdefault(target["id"], {"@type": "Connection", "id": target["id"], "name": target.get("name"), "field": []})
            fld = {"@type": "Field", "id": row["field"], "value": value, "useDefault": False}
            if row.get("secret") or "env" in row:
                fld["usesEncryption"] = True
            c["field"].append(fld)
            report.append({**line, "action": "set" if apply else "would set"})
            continue
        ptarget = props.get(row.get("component_id")) or props.get(row["component"])
        if ptarget and any(v.get("key") == row["field"] or v.get("label") == row["field"]
                           for v in ptarget.get("ProcessPropertyValue", []) or []):
            pp = upd_prop.setdefault(ptarget["id"], {"@type": "OverrideProcessProperty", "id": ptarget["id"],
                                                     "name": ptarget.get("name"), "ProcessPropertyValue": []})
            key = next(v.get("key") for v in ptarget["ProcessPropertyValue"] if v.get("key") == row["field"] or v.get("label") == row["field"])
            pp["ProcessPropertyValue"].append({"@type": "ProcessPropertyValue", "key": key, "value": value, "useDefault": False})
            report.append({**line, "action": "set" if apply else "would set"})
            continue
        report.append({**line, "action": "not extensible",
                       "reason": "the deployed process does not declare this field as an extension"})
    body = {"@type": "EnvironmentExtensions", "environmentId": eid, "extensionGroupId": current.get("extensionGroupId", ""),
            "id": current.get("id", eid), "partial": True}
    if upd_conn:
        body["connections"] = {"@type": "Connections", "connection": list(upd_conn.values())}
    if upd_prop:
        body["processProperties"] = {"@type": "OverrideProcessProperties", "ProcessProperty": list(upd_prop.values())}
    sent = False
    if apply and (upd_conn or upd_prop):
        p.post(f"EnvironmentExtensions/{eid}/update", body)
        sent = True
    common.log_activity("extensions_apply", {"flow_name": flow, "env": env, "sent": sent,
                                             "set": sum(r["action"] in ("set", "would set") for r in report)})
    return {"environment": env, "applied": sent, "rows": report}


# ----------------------------------------------------------------------------- schedules
def _schedule_obj(p: Platform, process_id: str, atom_id: str) -> dict:
    res = p.query("ProcessSchedules", [eq("atomId", atom_id), eq("processId", process_id)])
    if not res:
        raise PlatformError("no schedule object: is the process deployed to an environment this runtime is attached to?")
    return res[0]


def cron_to_schedule(spec: str) -> dict:
    parts = spec.split()
    if len(parts) != 5:
        raise common.ConfigError("--cron needs 5 fields: minutes hours days-of-month months days-of-week")
    m, h, dom, mon, dow = parts
    return {"@type": "Schedule", "minutes": m, "hours": h, "daysOfMonth": dom, "months": mon,
            "daysOfWeek": dow, "years": "*"}


def schedule_set(p: Platform, process_id: str, atom_id: str, sched: dict | None, apply: bool) -> dict:
    obj = _schedule_obj(p, process_id, atom_id)
    body = {"@type": "ProcessSchedules", "id": obj["id"], "atomId": atom_id, "processId": process_id,
            "Schedule": [sched] if sched else [], "Retry": obj.get("Retry") or {"@type": "ScheduleRetry", "maxRetry": 5}}
    if apply:
        p.post(f"ProcessSchedules/{obj['id']}/update", body)
        status = p.query("ProcessScheduleStatus", [eq("atomId", atom_id), eq("processId", process_id)])
        if status:
            p.post(f"ProcessScheduleStatus/{status[0]['id']}/update",
                   {"@type": "ProcessScheduleStatus", "id": status[0]["id"], "atomId": atom_id,
                    "processId": process_id, "enabled": bool(sched)})
    common.log_activity("schedule_set", {"process_id": process_id, "atom_id": atom_id, "applied": apply,
                                         "schedule": sched or "off"})
    return {"applied": apply, "schedule": sched or "off", "previous": obj.get("Schedule", [])}


# ----------------------------------------------------------------------------- CLI
def _props(items: list[str] | None) -> dict[str, str]:
    out = {}
    for it in items or []:
        if "=" not in it:
            raise common.ConfigError(f"--property needs NAME=VALUE, got {it!r}")
        k, v = it.split("=", 1)
        out[k] = v
    return out


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _write_results(flow: str | None, name: str, obj: dict) -> Path | None:
    if not (flow and common.output_exists(flow)):
        return None
    d = common.flow_output_dir(flow) / "TestCases"
    d.mkdir(exist_ok=True)
    f = d / name
    f.write_text(json.dumps(obj, indent=2, default=str), encoding="utf-8")
    return f


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("atoms"); a.add_argument("--env", choices=["stg", "prod"], required=True)

    d = sub.add_parser("deployments")
    d.add_argument("--component-id"); d.add_argument("--flow-name"); d.add_argument("--component")
    d.add_argument("--env", choices=["stg", "prod"], required=True)

    x = sub.add_parser("execute")
    x.add_argument("--process-id"); x.add_argument("--flow-name"); x.add_argument("--process")
    x.add_argument("--atom-id"); x.add_argument("--property", action="append")
    x.add_argument("--wait", type=int, default=300); x.add_argument("--logs", action="store_true")
    x.add_argument("--expect", action="append", default=[])

    e = sub.add_parser("executions")
    e.add_argument("--process-id"); e.add_argument("--flow-name"); e.add_argument("--process")
    e.add_argument("--status"); e.add_argument("--since"); e.add_argument("--limit", type=int, default=10)

    lg = sub.add_parser("logs")
    lg.add_argument("--execution-id", required=True); lg.add_argument("--flow-name")
    lg.add_argument("--level", default="ALL", choices=["ALL", "SEVERE", "WARNING", "INFO", "CONFIG", "FINE", "FINER", "FINEST"])
    lg.add_argument("--expect", action="append", default=[])

    t = sub.add_parser("api-test")
    t.add_argument("--folder", required=True); t.add_argument("--env", default="stg", choices=["stg", "prod"])
    t.add_argument("--flow-name")

    ex = sub.add_parser("extensions")
    ex.add_argument("action", choices=["get", "template", "apply"])
    ex.add_argument("--env", choices=["stg", "prod"], required=True); ex.add_argument("--flow-name")
    ex.add_argument("--apply", action="store_true"); ex.add_argument("--confirm-prod", action="store_true")

    s = sub.add_parser("schedule")
    s.add_argument("action", choices=["get", "set", "off"])
    s.add_argument("--process-id"); s.add_argument("--flow-name"); s.add_argument("--process")
    s.add_argument("--atom-id"); s.add_argument("--every-minutes", type=int); s.add_argument("--cron")
    s.add_argument("--apply", action="store_true"); s.add_argument("--confirm-prod", action="store_true")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "extensions" and args.action == "template":
            if not args.flow_name:
                raise common.ConfigError("--flow-name is required")
            print(f"[OK] wrote {extension_template(args.flow_name, args.env)}")
            return 0
        p = Platform()
        if args.cmd == "atoms":
            _print(atoms(p, env_id(p.config, args.env)))
            return 0
        if args.cmd == "deployments":
            rows = deployments(p, component_id(args), env_id(p.config, args.env))
            _print(rows)
            if not rows:
                print(f"[FAIL] not deployed to {args.env.upper()}")
                return 1
            print(f"[OK] deployed to {args.env.upper()}")
            return 0
        if args.cmd == "execute":
            atom = args.atom_id or p.config.get("BOOMI_TEST_ATOM_ID")
            if not atom:
                raise common.ConfigError("BOOMI_TEST_ATOM_ID is empty in .env (or pass --atom-id)")
            rec = execute(p, component_id(args), atom, _props(args.property), args.wait)
            out: dict = {"execution": rec}
            if args.logs and rec.get("executionId"):
                text = process_log(p, rec["executionId"])
                saved = save_log(args.flow_name, rec["executionId"], text)
                out["log_file"] = str(saved) if saved else None
                out["checks"] = check_expect(text, args.expect)
                if not saved:
                    print(text)
            _print(out)
            _write_results(args.flow_name, f"execution-{common.safe_name(rec.get('executionId') or rec['requestId'])}.json", out)
            failed = rec.get("status") not in ("COMPLETE", "COMPLETE_WARN") or any(not c["found"] for c in out.get("checks", []))
            return 1 if failed else 0
        if args.cmd == "executions":
            pid = component_id(args) if (args.process_id or args.process) else None
            _print(executions(p, pid, args.status, args.since, args.limit))
            return 0
        if args.cmd == "logs":
            text = process_log(p, args.execution_id, args.level)
            saved = save_log(args.flow_name, args.execution_id, text)
            print(text)
            if saved:
                print(f"\n[OK] saved to {saved}")
            checks = check_expect(text, args.expect)
            if checks:
                _print(checks)
            return 1 if any(not c["found"] for c in checks) else 0
        if args.cmd == "api-test":
            res = api_test(p, Path(args.folder), args.env)
            _print(res)
            _write_results(args.flow_name, f"test-results-{Path(args.folder).name}.json", res)
            return 1 if res["failed"] else 0
        if args.cmd == "extensions":
            eid = env_id(p.config, args.env)
            if args.action == "get":
                cur = p.get(f"EnvironmentExtensions/{eid}").json()
                # Show which fields are extensible; values only as set / masked, never in clear.
                view = {"connections": [{"name": c.get("name"), "id": c.get("id"), "fields": [
                            {"id": f.get("id"), "set": bool(f.get("value")) or bool(f.get("encryptedValueSet")),
                             "useDefault": f.get("useDefault")} for f in c.get("field", []) or []]}
                            for c in (cur.get("connections", {}) or {}).get("connection", []) or []],
                        "processProperties": [{"name": pp.get("name"), "id": pp.get("id"), "keys": [
                            {"key": v.get("key"), "label": v.get("label"), "set": bool(v.get("value"))}
                            for v in pp.get("ProcessPropertyValue", []) or []]}
                            for pp in (cur.get("processProperties", {}) or {}).get("ProcessProperty", []) or []]}
                _print(view)
                return 0
            if not args.flow_name:
                raise common.ConfigError("--flow-name is required")
            if args.env == "prod" and args.apply and not args.confirm_prod:
                print("[FAIL] PROD extensions need --confirm-prod, after the architect confirms in chat")
                return 1
            res = extensions_apply(p, args.flow_name, args.env, args.apply)
            _print(res)
            if not args.apply:
                print("\nDry run. Add --apply to send.")
            return 0
        if args.cmd == "schedule":
            atom = args.atom_id or p.config.get("BOOMI_TEST_ATOM_ID")
            if not atom:
                raise common.ConfigError("BOOMI_TEST_ATOM_ID is empty in .env (or pass --atom-id)")
            pid = component_id(args)
            prod = p.config.get("BOOMI_ENVIRONMENT_ID_PROD")
            if args.action != "get" and args.apply and prod and prod in atom_environments(p, atom) and not args.confirm_prod:
                raise Refused("refused: this runtime is attached to PROD; schedule changes there need --confirm-prod, "
                              "after the architect confirms in chat")
            if args.action == "get":
                _print(_schedule_obj(p, pid, atom))
                return 0
            sched = None
            if args.action == "set":
                if args.every_minutes:
                    n = args.every_minutes
                    if not (1 <= n <= 59 or (n % 60 == 0 and 60 <= n <= 1440)):
                        raise common.ConfigError("--every-minutes: 1-59, or whole hours (60, 120 ...)")
                    sched = ({"@type": "Schedule", "minutes": f"0-59/{n}", "hours": "*", "daysOfMonth": "*",
                              "months": "*", "daysOfWeek": "*", "years": "*"} if n < 60 else
                             {"@type": "Schedule", "minutes": "0", "hours": f"0-23/{n // 60}", "daysOfMonth": "*",
                              "months": "*", "daysOfWeek": "*", "years": "*"})
                elif args.cron:
                    sched = cron_to_schedule(args.cron)
                else:
                    raise common.ConfigError("schedule set needs --every-minutes or --cron")
            _print(schedule_set(p, pid, atom, sched, args.apply))
            if not args.apply:
                print("\nDry run. Add --apply to send.")
            return 0
    except Refused as e:
        print(f"[FAIL] {e}")
        return 1
    except (common.ConfigError, PlatformError, FileNotFoundError, KeyError, json.JSONDecodeError) as e:
        print(f"[FAIL] {e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
