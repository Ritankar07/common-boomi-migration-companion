"""
apim.py — API management for the APIs this workspace builds (/boomi-apim).

A Python port of the official Boomi Companion APIM skills (OfficialBoomi/bc-apim), so it runs on
Windows (Command Prompt), macOS and Linux without bash, curl or jq. Reference material:
references/apim/{api-gateway,api-control-plane,cloud-api-management}/.

Three API families, three credential models (all read from .env, never from arguments):
  gateway  Boomi API Gateway        Basic BOOMI_TOKEN.<BOOMI_USERNAME>:<BOOMI_API_TOKEN>, {BOOMI_API_URL}/apim/api/rest/v1/{account}
  acp      API Control Plane (ACP)  Bearer platform JWT (from the same credentials) or ACP_TOKEN; ACP_BASE_URL optional
  cam      Cloud API Management     OAuth password grant with CAM_API_KEY/SECRET, CAM_USERNAME/PASSWORD, CAM_AREA_UUID

Planning layer (no API changes):
  python scripts/apim.py check                                     which APIM products are reachable
  python scripts/apim.py design   --folder <Interface folder> [--platform gateway|acp|cam]
  python scripts/apim.py set      --folder F --id A03 --value "<change>"      (MODIFY APIM)
  python scripts/apim.py openapi  --folder F                      generated OpenAPI 3 for the API
  python scripts/apim.py apply    --folder F [--env stg|prod] [--consumer "<App name>"] [--dry-run]

Direct operations (mirroring the upstream scripts; every write needs the plan approved first):
  python scripts/apim.py gateway plan|application|key|published-api|auth-source|deployment <op> ...
  python scripts/apim.py acp     env-check|gateway|environment|org|discovery|api|policy-template|plan|product|application|subscription|approval|job <op> ...
  python scripts/apim.py cam     env-check|domain|service|endpoint|import|package|app|key <op> ...
Run any group with --help. Keys, secrets and tokens are masked unless --show is given.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

import boomi_common as common

TIMEOUT = int(os.environ.get("BOOMI_TIMEOUT", "60") or 60)
VERIFY = os.environ.get("BOOMI_VERIFY_SSL", "true").lower() != "false"
UA = "common-boomi-migration-companion/apim"
SECRET_KEYS = {"key", "apikey", "apiKey", "apiSecret", "secret", "password", "aiAgentKey",
               "agentToken", "token", "access_token"}


class ApimError(Exception):
    pass


# =============================================================================== helpers
def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def require(*names: str) -> None:
    missing = [n for n in names if not env(n)]
    if missing:
        raise ApimError(f"Missing in .env: {', '.join(missing)} (values are never passed as arguments)")


def mask(obj: Any, show: bool) -> Any:
    if show:
        return obj
    if isinstance(obj, dict):
        return {k: (("****" + v[-4:] if len(v) > 4 else "****") if k in SECRET_KEYS and isinstance(v, str) and v
                    else mask(v, show)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask(v, show) for v in obj]
    return obj


def body_arg(value: str | None) -> Any:
    """A JSON body from a file path or an inline JSON string."""
    if value is None:
        return None
    p = Path(value)
    text = p.read_text(encoding="utf-8") if p.is_file() else value
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ApimError(f"body is not valid JSON ({e})") from e


def filters(pairs: list[str] | None) -> dict:
    out = {}
    for p in pairs or []:
        if "=" not in p:
            raise ApimError(f"filter '{p}' must be field=value")
        k, v = p.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def emit(data: Any, show: bool = False) -> None:
    if data is None or data == "":
        print("OK")
    elif isinstance(data, (dict, list)):
        print(json.dumps(mask(data, show), indent=2))
    else:
        print(data)


def _check(r: requests.Response, what: str) -> Any:
    if not (200 <= r.status_code < 300):
        raise ApimError(f"{what}: HTTP {r.status_code}: {r.text[:800]}")
    if not r.content:
        return None
    try:
        return r.json()
    except ValueError:
        return r.text


# =============================================================================== Boomi API Gateway
class Gateway:
    """references/apim/api-gateway/api_convention.md"""

    def __init__(self) -> None:
        require("BOOMI_USERNAME", "BOOMI_API_TOKEN", "BOOMI_ACCOUNT_ID")
        base = env("BOOMI_API_URL", "https://api.boomi.com").rstrip("/")
        self.base = f"{base}/apim/api/rest/v1/{env('BOOMI_ACCOUNT_ID')}"
        self.s = requests.Session()
        self.s.auth = (common.api_token_user(env("BOOMI_USERNAME")), env("BOOMI_API_TOKEN"))
        self.s.headers.update({"Accept": "application/json", "User-Agent": UA})
        self.s.verify = VERIFY

    def call(self, method: str, path: str, **kw) -> requests.Response:
        for wait in (0.5, 1, 2, 4, 8, None):   # 10 req/s limit -> 503, retried with back-off
            r = self.s.request(method, f"{self.base}/{path}", timeout=TIMEOUT, **kw)
            if r.status_code != 503 or wait is None:
                return r
            print(f"WARN: HTTP 503 (rate limit); retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
        return r

    def query(self, obj: str, flt: dict | None = None, between: tuple | None = None) -> list:
        exprs = [{"operator": "EQUALS", "property": k, "argument": [v]} for k, v in (flt or {}).items()]
        if between:
            exprs.append({"operator": "BETWEEN", "property": between[0], "argument": list(between[1:])})
        qf: dict = {}
        if len(exprs) == 1:
            qf = {"expression": exprs[0]}
        elif exprs:
            qf = {"expression": {"operator": "and", "nestedExpression": exprs}}
        data = _check(self.call("POST", f"{obj}/query", json={"QueryFilter": qf}), f"{obj} query") or {}
        out = list(data.get("result", []))
        token = data.get("queryToken")
        while token:
            r = self.call("POST", f"{obj}/queryMore", data=token, headers={"Content-Type": "text/plain"})
            if not (200 <= r.status_code < 300):
                print(f"WARN: {obj}/queryMore failed (HTTP {r.status_code}); partial results", file=sys.stderr)
                break
            d = r.json()
            out += d.get("result", [])
            token = d.get("queryToken")
        return out

    def get(self, obj: str, oid: str) -> Any:
        return _check(self.call("GET", f"{obj}/{quote(oid)}"), f"{obj} get")

    def create(self, obj: str, body: dict) -> Any:
        if obj == "plan" and "status" in body:
            raise ApimError("never send 'status' in a Plan body (the API rejects it)")
        return _check(self.call("POST", f"{obj}/", json=body), f"{obj} create")

    def update(self, obj: str, oid: str, body: dict) -> Any:
        """Full replace (except ApiKey planId): re-send every field you want to keep."""
        if obj == "plan" and "status" in body:
            raise ApimError("never send 'status' in a Plan body (the API rejects it)")
        return _check(self.call("POST", f"{obj}/{quote(oid)}/update", json=body), f"{obj} update")

    def delete(self, obj: str, oid: str) -> Any:
        return _check(self.call("DELETE", f"{obj}/{quote(oid)}"), f"{obj} delete")

    def add_plan(self, triples: list[tuple[str, str, str]]) -> Any:
        """XML-only action (planAssociation). Detaching has no working API: use the UI."""
        assoc = "".join(f'<apim:association componentId="{c}" environmentId="{e}" planId="{p}"/>' for c, e, p in triples)
        xml = ('<apim:PlanAssociations xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
               'xmlns:bns="http://api.platform.boomi.com/" xmlns:apim="http://apim.api.platform.boomi.com/">'
               f"{assoc}</apim:PlanAssociations>")
        return _check(self.call("POST", "planAssociation", data=xml.encode("utf-8"),
                                headers={"Content-Type": "application/xml"}), "add plan to deployment")

    def send_changes(self, auth_source_id: str) -> Any:
        return _check(self.call("POST", f"sendChangesToAuthSource/{quote(auth_source_id)}", data=b""),
                      "send changes to authentication source")


GATEWAY_OBJECTS = {  # CLI group -> API object path (casing as the API requires)
    "plan": "plan", "application": "Application", "key": "apiKey", "published-api": "PublishedApi",
    "auth-source": "AuthenticationSource", "auth-user": "AuthenticationSourceUser",
    "auth-group": "AuthenticationSourceGroup", "auth-role": "AuthenticationSourceRole",
}
QUERY_ONLY = {"published-api", "auth-source"}


def cmd_gateway(a: argparse.Namespace) -> Any:
    g = Gateway()
    if a.object == "deployment":
        if a.op != "add-plan":
            raise ApimError("deployment supports add-plan only (detaching a plan has no working API: use the UI, Deployed APIs > Plans)")
        return g.add_plan([(a.component_id, a.environment_id, a.plan_id)])
    if a.object == "auth-source" and a.op == "send-changes":
        return g.send_changes(a.id)
    obj = GATEWAY_OBJECTS[a.object]
    if a.op == "list":
        return g.query(obj, filters(a.filter))
    if a.object in QUERY_ONLY:
        raise ApimError(f"{a.object} is query-only")
    if a.op == "get":
        return g.get(obj, a.id)
    if a.op == "create":
        return g.create(obj, body_arg(a.body))
    if a.op == "update":
        return g.update(obj, a.id, body_arg(a.body))
    if a.op == "delete":
        return g.delete(obj, a.id)
    if a.op == "usage" and obj == "plan":
        return _check(g.call("GET", f"plan/{quote(a.id)}/usage"), "plan usage")
    if a.op == "call-count" and obj == "apiKey":
        key = (g.get("apiKey", a.id) or {}).get("key")
        if not key:
            raise ApimError("key has no value")
        return g.query("KeyCallCount", {"apiKey": key}, between=("timeBlock", a.start, a.end))
    raise ApimError(f"unsupported: gateway {a.object} {a.op}")


# =============================================================================== API Control Plane
class ACP:
    """references/apim/api-control-plane/api_convention.md"""

    def __init__(self) -> None:
        self.base = env("ACP_BASE_URL")
        if not self.base:
            require("BOOMI_ACCOUNT_ID")
            sub = env("BOOMI_ACCOUNT_ID").lower().replace("_", "-")
            self.base = f"https://{sub}.backend.na.controlplane.boomi.com"
        self.base = self.base.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA})
        self.s.verify = VERIFY
        self.source = "pat" if env("ACP_TOKEN") else "jwt"
        self.issued = 0.0
        self._token = env("ACP_TOKEN")
        if self.source == "jwt":
            require("BOOMI_USERNAME", "BOOMI_API_TOKEN", "BOOMI_ACCOUNT_ID")

    def token(self) -> str:
        if self.source == "jwt" and (not self._token or time.time() - self.issued > 240):   # JWT lives 300 s
            url = f"{env('BOOMI_API_URL', 'https://api.boomi.com').rstrip('/')}/auth/jwt/generate/{env('BOOMI_ACCOUNT_ID')}"
            r = requests.get(url, auth=(common.api_token_user(env("BOOMI_USERNAME")), env("BOOMI_API_TOKEN")),
                             headers={"User-Agent": UA}, timeout=TIMEOUT, verify=VERIFY)   # no Accept header (406)
            if r.status_code != 200 or not r.text.strip():
                raise ApimError(f"could not obtain a Boomi platform JWT (HTTP {r.status_code}); check BOOMI_* or set ACP_TOKEN")
            self._token, self.issued = r.text.strip(), time.time()
        return self._token

    def call(self, method: str, path: str, params: dict | None = None, **kw) -> requests.Response:
        h = {"Authorization": f"Bearer {self.token()}", "Accept": "application/json"}
        h.update(kw.pop("headers", {}))
        return self.s.request(method, f"{self.base}/{path.lstrip('/')}", params=params, headers=h,
                              timeout=TIMEOUT, **kw)

    def req(self, method: str, path: str, params: dict | None = None, **kw) -> Any:
        return _check(self.call(method, path, params, **kw), f"{method} /{path}")

    def public(self, path: str) -> Any:
        return _check(self.s.get(f"{self.base}/{path}", headers={"Accept": "application/json"}, timeout=TIMEOUT), path)

    def wait_job(self, job_id: str, timeout: int = 300) -> Any:
        end = time.time() + timeout
        while True:
            r = self.call("GET", f"jobs/{job_id}")
            if r.status_code == 404:
                r = self.call("GET", f"boomi-jobs/{job_id}")
            d = _check(r, f"job {job_id}") or {}
            state = d.get("jobStatus") or d.get("state")
            if state in ("SUCCEEDED", "COMPLETED"):
                return d
            if state in ("FAILED", "DELETED", "DISCARDED", "CANCELLED"):
                raise ApimError(f"job {job_id} ended in state {state}: {json.dumps(d)[:600]}")
            if time.time() > end:
                raise ApimError(f"job {job_id} still {state} after {timeout}s")
            time.sleep(3)


ACP_COLLECTIONS = {"gateway": "apiGateways", "environment": "environments", "org": "organizations",
                   "api": "apis", "policy-template": "apiPolicyTemplates", "plan": "plans",
                   "product": "apiProducts", "application": "applications",
                   "subscription": "subscriptions", "approval": "approvalRequests"}


def cmd_acp(a: argparse.Namespace) -> Any:
    c = ACP()
    if a.resource == "env-check":
        out = {"base_url": c.base, "credential": "ACP_TOKEN" if c.source == "pat" else "Boomi platform JWT"}
        out["serverInfo"] = c.public("serverInfo")
        out["saasInfo"] = c.public("saasInfo")
        out["user"] = c.req("GET", "users/current")
        out["tierLimits"] = c.req("GET", "tierLimits")
        return out
    if a.resource == "discovery":
        body = {"discoverApis": not a.no_apis, "discoverComponents": not a.no_components,
                "discoverCustomFields": False, "discoverApiPolicyTemplates": a.policy_templates,
                "ignoreExclusions": False}
        if a.environment:
            body["environments"] = a.environment
        d = c.req("POST", "discovery/async", json=body)
        return c.wait_job(d["id"]) if isinstance(d, dict) and d.get("id") else d
    if a.resource == "job":
        return c.wait_job(a.id) if a.op == "wait" else c.req("GET", f"jobs/{a.id}")
    coll = ACP_COLLECTIONS[a.resource]
    params = dict(filters(a.filter))
    op = a.op
    if op == "list":
        params.setdefault("size", "50")
        return c.req("GET", coll, params)
    if op == "get":
        return c.req("GET", f"{coll}/{a.id}")
    if op == "create":
        return c.req("POST", coll, json=body_arg(a.body))
    if op == "update":
        return c.req("PUT", f"{coll}/{a.id}", json=body_arg(a.body))
    if op == "delete":
        return c.req("DELETE", f"{coll}/{a.id}")
    # resource-specific operations
    if a.resource == "api":
        if op == "deployments":
            return c.req("GET", f"apis/{a.id}/deployments", {"size": "50"})
        if op in ("upload-spec", "upload-version-spec"):
            path = f"apis/{a.id}/file" if op == "upload-spec" else f"apis/{a.id}/versions/{a.version}/spec"
            with open(a.file, "rb") as fh:
                return c.req("PUT", path, files={"file": (Path(a.file).name, fh)})
        if op == "spec-info":
            return c.req("GET", f"apis/{a.id}/versions/{a.version}/spec/info")
        if op == "lint":
            return c.req("GET", f"apis/{a.id}/versions/{a.version}/spec/lint", {"size": "50"})
        if op == "assign-policy-template":
            return c.req("POST", f"apis/{a.id}/deployments/{a.deployment}/assignApiPolicyTemplate", json=body_arg(a.body))
    if a.resource == "product":
        sub = {"add-api": "apis", "add-plan": "plans", "allow-org": "organizations"}.get(op)
        if sub:
            return c.req("PUT", f"apiProducts/{a.id}/{sub}/{a.target}")
        if op in ("apis", "plans", "subscriptions"):
            return c.req("GET", f"apiProducts/{a.id}/{op}", {"size": "50"})
    if a.resource == "subscription":
        if op == "deploy":
            d = c.req("POST", f"subscriptions/{a.id}/deploy/async")
            return c.wait_job(d["id"]) if isinstance(d, dict) and d.get("id") else d
        if op == "keys":
            return c.req("GET", f"subscriptions/{a.id}/accessPermissions")
    if a.resource == "approval" and op in ("approve", "decline"):
        body = {"comment": a.comment or ""} if op == "decline" else None
        return c.req("POST", f"approvalRequests/{a.id}/{op}", json=body)
    raise ApimError(f"unsupported: acp {a.resource} {op}")


# =============================================================================== Cloud API Management
class CAM:
    """references/apim/cloud-api-management/request_body.md (V3 REST, OAuth password grant)"""

    def __init__(self) -> None:
        require("CAM_API_KEY", "CAM_API_SECRET", "CAM_USERNAME", "CAM_PASSWORD", "CAM_AREA_UUID")
        self.base = env("CAM_API_URL", "https://api.mashery.com").rstrip("/")
        self.qps = float(env("CAM_QPS", "2") or 2)
        self.last = 0.0
        self._token = ""
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA})

    def _throttle(self) -> None:
        wait = self.last + 1 / self.qps - time.time()
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()

    def token(self) -> str:
        if not self._token:
            self._throttle()
            r = requests.post(f"{self.base}/v3/token", auth=(env("CAM_API_KEY"), env("CAM_API_SECRET")),
                              data={"grant_type": "password", "username": env("CAM_USERNAME"),
                                    "password": env("CAM_PASSWORD"), "scope": env("CAM_AREA_UUID")},
                              headers={"User-Agent": UA}, timeout=60)
            tok = r.json().get("access_token") if r.status_code == 200 else None
            if not tok:
                raise ApimError(f"CAM token request failed (HTTP {r.status_code}); check CAM_* in .env")
            self._token = tok
        return self._token

    def req(self, method: str, path: str, body: Any = None) -> Any:
        if method == "DELETE":
            raise ApimError("CAM deletes are done by a user in Control Center")
        attempt, reauthed = 0, False
        while True:
            self._throttle()
            r = self.s.request(method, f"{self.base}/v3/rest/{path.lstrip('/')}", json=body, timeout=60,
                               headers={"Authorization": f"Bearer {self.token()}", "Accept": "application/json"})
            if r.status_code == 401 and not reauthed:
                self._token, reauthed = "", True
                continue
            over = r.status_code == 429 or (r.status_code == 403 and "QPS" in (r.headers.get("X-Mashery-Error-Code", "") + r.text))
            if over and attempt < 4:
                time.sleep(1 << attempt)
                attempt += 1
                continue
            return _check(r, f"{method} {path}")

    def get_all(self, path: str, fields: str, mode: str = "item") -> list:
        out, offset = [], 0
        sep = "&" if "?" in path else "?"
        while True:
            page = self.req("GET", f"{path}{sep}fields={fields}&limit=100&offset={offset}") or []
            out += page
            if len(page) < 100:
                return out
            offset += 100 if mode == "item" else 1


CAM_ENDPOINT_FIELDS = ("id,name,requestPathAlias,publicDomains,systemDomains,outboundRequestTargetPath,"
                       "requestAuthenticationType,apiKeyValueLocations,apiKeyValueLocationKey,supportedHttpMethods")
CAM_PLAN_FIELDS = ("id,name,description,qpsLimitCeiling,rateLimitCeiling,rateLimitPeriod,maxNumKeysAllowed,"
                   "adminKeyProvisioningEnabled,selfServiceKeyProvisioningEnabled,services.id,services.name,"
                   "services.endpoints.id,services.endpoints.name")
CHILD_ARRAYS = ("endpoints", "plans", "services", "methods")


def _no_child_arrays(body: dict) -> dict:
    bad = [k for k in CHILD_ARRAYS if k in (body or {})]
    if bad:
        raise ApimError(f"update body contains '{bad[0]}': a PUT replaces that array wholesale; use the child command")
    return body


def cmd_cam(a: argparse.Namespace) -> Any:
    c = CAM()
    r, op = a.resource, a.op
    if r == "env-check":
        return {"base_url": c.base, "token": "obtained", "services_sample": c.req("GET", "services?limit=1&fields=id,name")}
    if r == "domain":
        if op == "list":
            return c.get_all("domains", "id,domain,status,description")
        if op == "create":
            return c.req("POST", "domains", {"domain": a.id, "status": "active", **({"description": a.description} if a.description else {})})
    if r == "service":
        if op == "list":
            return c.get_all("services", "id,name,description,version,endpoints.id,endpoints.name,endpoints.requestPathAlias")
        if op == "get":
            return c.req("GET", f"services/{a.id}?fields=id,name,description,version,endpoints.id,endpoints.name")
        if op == "create":
            return c.req("POST", "services", body_arg(a.body))
        if op == "update":
            return c.req("PUT", f"services/{a.id}", _no_child_arrays(body_arg(a.body)))
    if r == "endpoint":
        if op == "list":
            return c.get_all(f"services/{a.id}/endpoints", CAM_ENDPOINT_FIELDS)
        if op == "create":
            return c.req("POST", f"services/{a.id}/endpoints", body_arg(a.body))
        if op == "update":
            return c.req("PUT", f"services/{a.id}/endpoints/{a.target}", _no_child_arrays(body_arg(a.body)))
    if r == "import":
        doc = body_arg(a.body)
        res = c.req("POST", f"transform?sourceFormat={a.format}&targetFormat=masheryapi&publicDomain={quote(a.public_domain)}", doc) or {}
        for k in ("validationErrors", "feasibilityErrors"):
            for e in res.get(k) or []:
                print(f"{k}: {e}", file=sys.stderr)
        if a.create:
            if not res.get("document"):
                raise ApimError("transform returned no document; nothing created")
            return c.req("POST", "services", res["document"])
        return res
    if r == "package":
        if op == "list":
            return c.get_all("packages", "id,name,description,created,updated")
        if op == "create":
            body = body_arg(a.body)
            if body.get("notifyDeveloperPeriod") == "never":
                raise ApimError('notifyDeveloperPeriod "never" returns a misleading 400; omit it')
            return c.req("POST", "packages", body)
        if op == "plan-create":
            return c.req("POST", f"packages/{a.id}/plans", body_arg(a.body))
        if op == "plan-get":
            return c.req("GET", f"packages/{a.id}/plans/{a.target}?fields={CAM_PLAN_FIELDS}")
        if op == "plan-add-endpoint":
            plan = c.req("GET", f"packages/{a.id}/plans/{a.target}?fields={CAM_PLAN_FIELDS}") or {}
            services = [{"id": s["id"], "endpoints": [{"id": e["id"]} for e in s.get("endpoints") or []]}
                        for s in plan.get("services") or []]
            svc = next((s for s in services if s["id"] == a.service), None)
            if not svc:
                svc = {"id": a.service, "endpoints": []}
                services.append(svc)
            if all(e["id"] != a.endpoint for e in svc["endpoints"]):
                svc["endpoints"].append({"id": a.endpoint})
            c.req("PUT", f"packages/{a.id}/plans/{a.target}", {"services": services})
            return c.req("GET", f"packages/{a.id}/plans/{a.target}?fields={CAM_PLAN_FIELDS}")
    if r == "app":
        if op == "members":
            path = "members" + (f"?filter=username:{quote(a.id)}" if a.id else "")
            return c.get_all(path, "id,username,email", "page")
        if op == "list":
            return c.get_all(f"members/{a.id}/applications" if a.id else "applications", "id,name,status,username", "page")
        if op == "create":
            members = c.get_all(f"members?filter=username:{quote(a.id)}", "id,username", "page")
            if not members:
                raise ApimError(f"no member with username '{a.id}'")
            return c.req("POST", f"members/{members[0]['id']}/applications", {"name": a.target, "username": a.id})
    if r == "key":
        if op == "list":
            return c.get_all(f"applications/{a.id}/packageKeys" if a.id else "packageKeys",
                             "id,apikey,secret,status,package.id,plan.id,created", "page")
        if op == "create":
            return c.req("POST", f"applications/{a.id}/packageKeys",
                         {"apikey": "", "secret": "", "status": "active", "limits": [],
                          "package": {"id": a.package}, "plan": {"id": a.target}})
        if op in ("enable", "disable"):
            return c.req("PUT", f"packageKeys/{a.id}", {"status": "active" if op == "enable" else "disabled"})
    raise ApimError(f"unsupported: cam {r} {op}")


# =============================================================================== planning layer
DEFAULT_PLAN = {"rateLimit": 600, "rateLimitUnit": "MINUTE", "quotaLimit": 1000000, "quotaLimitUnit": "MONTH",
                "maxMessageSize": 10485760}


def _folder(folder: str) -> Path:
    d = common.MIGRATION_OUTPUT_DIR / folder
    if not d.is_dir():
        raise ApimError(f"migration-output/{folder}/ not found: /boomi-apim runs after /migrate (and /deploy) of that interface")
    return d


def _plan_paths(folder: str) -> tuple[Path, Path, Path]:
    d = _folder(folder)
    return d / "MigrationPlan" / "apim-plan.json", d / "Documentations" / "apim-plan.md", d / "logs" / "apim-log.md"


def _apis_of(folder: str) -> list[dict]:
    """API endpoints of this interface, from the IR (trigger steps / consolidation) and the registry."""
    d = _folder(folder)
    ir = json.loads((d / "MigrationPlan" / "source-ir.json").read_text(encoding="utf-8")) if (d / "MigrationPlan" / "source-ir.json").exists() else {}
    meta = json.loads((d / "MigrationPlan" / "project.json").read_text(encoding="utf-8")) if (d / "MigrationPlan" / "project.json").exists() else {}
    members = set(meta.get("members") or [])
    reg = json.loads((d / "MigrationPlan" / "component-registry.json").read_text(encoding="utf-8")) if (d / "MigrationPlan" / "component-registry.json").exists() else {}
    api_comp = {n: e for n, e in reg.items()
                if re.search(r"api|webservice", str(e.get("component_type", "")), re.I) or n.endswith(" API")}
    apis = []
    for i in (ir.get("consolidation") or {}).get("integrations", []):
        if members and i.get("process") not in members:
            continue
        trig = str(i.get("trigger", "")).lower()
        steps = [s for s in ir.get("steps", []) if (s.get("config") or {}).get("boomi_component") == i.get("process")]
        ops = [{"verb": (s["config"].get("verb") or s["config"].get("method") or "").upper(),
                "path": s["config"].get("path") or s["config"].get("url_specifier") or s["config"].get("URLSpecifier") or ""}
               for s in steps if (s.get("config") or {}).get("verb") or (s.get("config") or {}).get("path")]
        if not ops:   # e.g. a TDD trigger line "api - POST /orders"
            ops = [{"verb": m.group(1).upper(), "path": m.group(2)}
                   for m in re.finditer(r"\b(get|post|put|patch|delete)\s+(/[^\s,;]*)",
                                         f"{i.get('trigger', '')} {i.get('trigger_detail', '')}", re.I)]
            if not ops:
                for s in steps:
                    blob = " ".join(str(v) for v in (s.get("config") or {}).values() if isinstance(v, str))
                    ops += [{"verb": m.group(1).upper(), "path": m.group(2)}
                            for m in re.finditer(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[^\s,;]*)", blob)]
        if not (ops or re.search(r"\b(api|http|rest|soap|webhook|endpoint|wss)\b", trig) or i.get("kind") == "api"):
            continue
        apis.append({"integration": i["process"], "operations": ops or [{"verb": "", "path": ""}],
                     "contracts": [c.get("name") for c in ir.get("contracts", [])]})
    comp = next(iter(api_comp.items()), (None, {}))
    for a in apis:
        a["api_service_component"] = comp[0]
        a["api_service_component_id"] = (comp[1] or {}).get("component_id")
    return apis


def _considerations(platform: str, prefix: str) -> list[dict]:
    rows = [
        ("A01", "APIM platform", {"gateway": "Boomi API Gateway (the account's own gateway; the API Service component is deployed to it)",
                                  "acp": "API Control Plane: discover the deployed API, register its OpenAPI, publish it as a product",
                                  "cam": "Cloud API Management: import the OpenAPI as a service whose endpoint forwards to the Boomi runtime"}[platform],
         "references/apim/*/concept_model.md"),
        ("A02", "Consumer authentication", "API keys (X-API-KEY) on every call, plus the gateway's existing Authentication Source - JWT preferred, then OpenID, then the first available. JWT or mutual TLS are the methods Boomi recommends. Keyless plans are not used.",
         "api-gateway/concept_model.md (Authentication Sources, Keyless Plans)"),
        ("A03", "Plan (rate and quota)", f"'{prefix}-Standard': {DEFAULT_PLAN['rateLimit']} calls per {DEFAULT_PLAN['rateLimitUnit'].lower()} (per gateway node), "
                                         f"{DEFAULT_PLAN['quotaLimit']:,} per {DEFAULT_PLAN['quotaLimitUnit'].lower()}, max message 10 MB. An existing plan with that name is reused.",
         "api-gateway/concept_model.md (Plans)"),
        ("A04", "Environments", "STG first (BOOMI_ENVIRONMENT_ID_STG); PROD only on request, after STG is verified.", "Production standards: deploy STG then PROD"),
        ("A05", "Consumers and keys", "None created by default. An application and key are created only when a consumer is named (apply --consumer). Keys are never shown unless asked.",
         "api-gateway/concept_model.md (Applications, API keys)"),
        ("A06", "Edge policies (UI only)", "Recommended in the gateway UI: request size limit, JSON / XML threat protection, CORS only for browser consumers, IP filtering for internal-only APIs. There is no API for policies.",
         "api-gateway/concept_model.md (Policies)"),
        ("A07", "API specification", "OpenAPI 3 generated from the source contract (Documentations/openapi.json), marked generated; replace it with the source's own OpenAPI when one exists.",
         "Source IR"),
        ("A08", "Published endpoint", "Looked up after deployment (PublishedApi) and recorded in Documentations/apim-plan.md for consumers.", "api-gateway/api_convention.md"),
    ]
    if platform == "acp":
        rows.append(("A09", "API product", "One RESTRICTED product per interface, owned by the API's organisation, no self-service subscription; the plan from A03 (quotaHits / rateLimit). Discovery runs with policy templates.",
                     "api-control-plane/SKILL-upstream.md (Productize)"))
    if platform == "cam":
        rows.append(("A09", "CAM domain and package", "Public domain must already be whitelisted (never created without confirmation); one package with one plan granting the imported endpoint.",
                     "cloud-api-management/SKILL-upstream.md (Expose an API)"))
    return [{"id": i, "area": ar, "decision": dec, "basis": b} for i, ar, dec, b in rows]


def design(folder: str, platform: str | None) -> dict:
    jp, mp, _ = _plan_paths(folder)
    prev = json.loads(jp.read_text(encoding="utf-8")) if jp.exists() else {}
    platform = platform or prev.get("platform") or "gateway"
    prefix = folder.split("_")[0] if "_" in folder else folder
    apis = _apis_of(folder)
    plan = {"folder": folder, "platform": platform, "apis": apis,
            "considerations": _considerations(platform, prefix),
            "overrides": prev.get("overrides", {}), "approved": False,
            "plan_body": {"name": f"{prefix}-Standard", "description": f"Standard plan for {folder}", **DEFAULT_PLAN}}
    blockers = []
    if not apis:
        blockers.append("No API trigger found for this interface: /boomi-apim applies only to API / webhook integrations.")
    if apis and not apis[0].get("api_service_component_id"):
        blockers.append("The API Service component has no componentId yet: push and deploy it first (/push, /deploy), or pass --component-id to apply.")
    plan["blockers"] = blockers
    jp.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    mp.write_text(render_plan(plan), encoding="utf-8")
    return plan


def render_plan(p: dict) -> str:
    L = [f"# API management plan - {p['folder']}", "",
         f"Platform: **{p['platform']}**. Change any row with `MODIFY APIM: <id> <change>`, then `APPROVE APIM`.", "",
         "| Integration | Operations | API Service component |", "|---|---|---|"]
    for a in p["apis"]:
        ops = ", ".join(f"{o['verb']} {o['path']}".strip() for o in a["operations"]) or "-"
        L.append(f"| {a['integration']} | {ops} | {a.get('api_service_component') or '-'} ({a.get('api_service_component_id') or 'not pushed'}) |")
    L += ["", "## Considerations (defaults)", "", "| Id | Area | Decision | Basis |", "|---|---|---|---|"]
    for c in p["considerations"]:
        dec = p["overrides"].get(c["id"], c["decision"])
        tag = "**Changed:** " if c["id"] in p["overrides"] else ""
        L.append(f"| {c['id']} | {c['area']} | {tag}{dec} | {c['basis']} |")
    if p.get("blockers"):
        L += ["", "## Not ready", ""] + [f"- {b}" for b in p["blockers"]]
    for k in ("published", "applied"):
        if p.get(k):
            L += ["", f"## {k.capitalize()}", "", "```json", json.dumps(p[k], indent=2), "```"]
    return "\n".join(L) + "\n"


def set_override(folder: str, cid: str, value: str) -> dict:
    jp, mp, _ = _plan_paths(folder)
    p = json.loads(jp.read_text(encoding="utf-8"))
    if cid not in {c["id"] for c in p["considerations"]}:
        raise ApimError(f"unknown consideration {cid}")
    p["overrides"][cid] = value
    if cid == "A01":
        low = value.lower()
        plat = "acp" if "control" in low or "acp" in low else "cam" if "cloud" in low or "cam" in low or "mashery" in low else "gateway"
        p = {**design(folder, plat), "overrides": p["overrides"]}
    if cid == "A03":   # "<n> per minute, <n> per month" style changes update the plan body
        m = re.search(r"(\d[\d,]*)\s*(?:calls?\s*)?per\s*(second|minute|hour)", value, re.I)
        q = re.search(r"(\d[\d,]*)\s*(?:calls?\s*)?per\s*(day|week|month)", value, re.I)
        if m:
            p["plan_body"].update(rateLimit=int(m.group(1).replace(",", "")), rateLimitUnit=m.group(2).upper())
        if q:
            p["plan_body"].update(quotaLimit=int(q.group(1).replace(",", "")), quotaLimitUnit=q.group(2).upper())
        n = re.search(r"name\s*[:=]?\s*'?([\w-]+)'?", value, re.I)
        if n:
            p["plan_body"]["name"] = n.group(1)
    p["approved"] = False
    jp.write_text(json.dumps(p, indent=2), encoding="utf-8")
    mp.write_text(render_plan(p), encoding="utf-8")
    return p


def openapi(folder: str) -> Path:
    d = _folder(folder)
    apis = _apis_of(folder)
    paths: dict = {}
    for a in apis:
        for o in a["operations"]:
            path = o["path"] or f"/{a['integration'].replace('MAIN_', '').lower()}"
            verb = (o["verb"] or "post").lower()
            op = {"operationId": a["integration"], "summary": f"{a['integration']} (generated from the source contract)",
                  "responses": {"200": {"description": "Success"}, "400": {"description": "Validation or business error"},
                                "500": {"description": "Technical error"}, "503": {"description": "Downstream unavailable"}}}
            if verb in ("post", "put", "patch"):
                op["requestBody"] = {"required": True, "content": {"application/json": {"schema": {"type": "object"}}}}
            paths.setdefault(path, {})[verb] = op
    doc = {"openapi": "3.0.3",
           "info": {"title": folder, "version": "1.0.0",
                    "description": "Generated by /boomi-apim from the migrated integration's source contract. Replace with the source's own OpenAPI when one exists."},
           "paths": paths,
           "components": {"securitySchemes": {"ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-KEY"}}},
           "security": [{"ApiKey": []}]}
    out = d / "Documentations" / "openapi.json"
    out.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return out


def _log(folder: str, line: str) -> None:
    _, _, lp = _plan_paths(folder)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(lp, "a", encoding="utf-8") as fh:
        fh.write(f"- {stamp} {line}\n")


def apply(folder: str, env_name: str, consumer: str | None, component_id: str | None, dry: bool) -> dict:
    jp, mp, _ = _plan_paths(folder)
    p = json.loads(jp.read_text(encoding="utf-8"))
    if not p.get("approved") and not dry:
        raise ApimError("the APIM plan is not approved: show it, get APPROVE APIM, then run approve")
    env_id = env("BOOMI_ENVIRONMENT_ID_PROD" if env_name == "prod" else "BOOMI_ENVIRONMENT_ID_STG")
    comp = component_id or (p["apis"][0].get("api_service_component_id") if p["apis"] else None)
    steps: list[str] = []
    result: dict = {"platform": p["platform"], "environment": env_name, "dry_run": dry}
    if p["platform"] == "gateway":
        if not env_id:
            raise ApimError(f"BOOMI_ENVIRONMENT_ID_{env_name.upper()} is empty in .env")
        if not comp:
            raise ApimError("no API Service componentId: push and deploy it first, or pass --component-id")
        g = Gateway()
        sources = g.query("AuthenticationSource")
        pick = next((s for t in ("JWT", "OPENID") for s in sources if s.get("type") == t), sources[0] if sources else None)
        if not pick:
            raise ApimError("the gateway has no Authentication Source: create one in the platform UI (it has no API), then apply again")
        result["auth_source"] = {k: pick.get(k) for k in ("name", "type", "authSourceId")}
        body = p["plan_body"]
        existing = g.query("plan", {"name": body["name"]})
        if existing:
            plan_id = existing[0]["planId"]
            steps.append(f"reuse plan {body['name']} ({plan_id})")
        elif dry:
            plan_id = "<new-plan-id>"
            steps.append(f"create plan {body['name']}")
        else:
            plan_id = g.create("plan", {k: v for k, v in body.items() if k != "status"})["planId"]
            steps.append(f"created plan {body['name']} ({plan_id})")
        published = g.query("PublishedApi", {"environmentId": env_id, "componentId": comp})
        if not published:
            raise ApimError(f"component {comp} is not deployed to the {env_name.upper()} gateway environment: run /deploy first")
        result["published"] = published
        if dry:
            steps.append(f"attach plan to deployment ({comp}, {env_name})")
        else:
            g.add_plan([(comp, env_id, plan_id)])
            steps.append(f"attached plan {plan_id} to deployment {comp} in {env_name}")
        if consumer:
            if dry:
                steps.append(f"create application '{consumer}' and an API key on plan {plan_id}")
            else:
                apps = g.query("Application", {"applicationName": consumer})
                app_id = apps[0]["applicationId"] if apps else g.create("Application", {"applicationName": consumer})["applicationId"]
                key = g.create("apiKey", {"apiId": comp, "environmentId": env_id, "applicationId": app_id, "planId": plan_id})
                result["consumer"] = {"application": consumer, "applicationId": app_id, "key": mask(key, False)}
                steps.append(f"application '{consumer}' ({app_id}) with key ****{str((key or {}).get('key', ''))[-4:]}")
        result["plan_id"] = plan_id
    elif p["platform"] == "acp":
        c = ACP()
        if dry:
            steps += ["run discovery (with policy templates)", "find the discovered API", "create or reuse plan and product",
                      "add API and plan to the product", "check subscribableStatus"]
        else:
            d = c.req("POST", "discovery/async", json={"discoverApis": True, "discoverComponents": True,
                                                       "discoverCustomFields": False, "discoverApiPolicyTemplates": True,
                                                       "ignoreExclusions": False})
            if isinstance(d, dict) and d.get("id"):
                c.wait_job(d["id"])
            steps.append("discovery finished")
            name = p["apis"][0]["api_service_component"] if p["apis"] else folder
            found = (c.req("GET", "apis", {"text": name, "deployed": "true", "size": "50"}) or {}).get("content", [])
            if not found:
                raise ApimError(f"API '{name}' not found in API Control Plane after discovery: is it deployed to a gateway linked to ACP?")
            api = found[0]
            body = p["plan_body"]
            plans = (c.req("GET", "plans", {"text": body["name"], "size": "50"}) or {}).get("content", [])
            plan = plans[0] if plans else c.req("POST", "plans", json={
                "displayName": body["name"], "quotaHits": body["quotaLimit"], "quotaInterval": body["quotaLimitUnit"],
                "rateLimit": max(1, body["rateLimit"] // 60) if body["rateLimitUnit"] == "MINUTE" else body["rateLimit"],
                "rateInterval": "SECOND" if body["rateLimitUnit"] == "MINUTE" else body["rateLimitUnit"]})
            prods = (c.req("GET", "apiProducts", {"text": folder.lower(), "size": "50"}) or {}).get("content", [])
            prod = prods[0] if prods else c.req("POST", "apiProducts", json={
                "name": re.sub(r"[^a-z0-9-]", "-", folder.lower()), "displayName": folder, "visibility": "RESTRICTED",
                "allowSelfServiceSubscription": False, "published": False, "mcpStatus": "DISABLED", "tags": [],
                **({"owner": api["owner"]["id"] if isinstance(api.get("owner"), dict) else api.get("owner")} if api.get("owner") else {})})
            c.req("PUT", f"apiProducts/{prod['id']}/apis/{api['id']}")
            c.req("PUT", f"apiProducts/{prod['id']}/plans/{plan['id']}")
            result["product"] = c.req("GET", f"apiProducts/{prod['id']}")
            steps.append(f"product {prod.get('displayName')} subscribable: {result['product'].get('subscribableStatus')}")
    else:
        # CAM needs two facts only the architect can confirm (the whitelisted public domain and the
        # Boomi runtime host the endpoint forwards to), so it runs as guided steps, not one apply.
        steps += ["cam domain list (the public domain must already be whitelisted)",
                  "cam import --body Documentations/openapi.json --public-domain <domain> --create",
                  "cam endpoint update: systemDomains = the Boomi runtime host from the published API URL",
                  "cam package create + plan-create + plan-add-endpoint",
                  "cam app create / key create only for a named consumer"]
        if not dry:
            raise ApimError("CAM is applied step by step with the cam commands (see the dry run); "
                            "/boomi-apim walks through them and confirms the domain and host first")
    result["steps"] = steps
    if not dry:
        p.setdefault("applied", {})[env_name] = {k: v for k, v in result.items() if k != "published"}
        p["published"] = result.get("published")
        jp.write_text(json.dumps(p, indent=2), encoding="utf-8")
        mp.write_text(render_plan(p), encoding="utf-8")
        for s in steps:
            _log(folder, f"[{p['platform']}/{env_name}] {s}")
    return result


def check() -> dict:
    out = {}
    for name, ctor, probe in (("gateway", Gateway, lambda o: len(o.query("AuthenticationSource"))),
                              ("acp", ACP, lambda o: (lambda u: u.get("role", "ok") if isinstance(u, dict) else "ok")(o.req("GET", "users/current"))),
                              ("cam", CAM, lambda o: len(o.req("GET", "services?limit=1&fields=id") or []))):
        try:
            obj = ctor()
            res = probe(obj)
            out[name] = {"reachable": True, "detail": res}
        except ApimError as e:
            out[name] = {"reachable": False, "detail": str(e)[:200]}
        except requests.RequestException as e:
            out[name] = {"reachable": False, "detail": f"network: {type(e).__name__}"}
    return out


# =============================================================================== CLI
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--show", action="store_true", help="print keys / secrets unmasked")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    d = sub.add_parser("design"); d.add_argument("--folder", required=True); d.add_argument("--platform", choices=["gateway", "acp", "cam"])
    s = sub.add_parser("set"); s.add_argument("--folder", required=True); s.add_argument("--id", required=True); s.add_argument("--value", required=True)
    ap_ = sub.add_parser("approve"); ap_.add_argument("--folder", required=True)
    o = sub.add_parser("openapi"); o.add_argument("--folder", required=True)
    y = sub.add_parser("apply"); y.add_argument("--folder", required=True); y.add_argument("--env", choices=["stg", "prod"], default="stg")
    y.add_argument("--consumer"); y.add_argument("--component-id"); y.add_argument("--dry-run", action="store_true")

    g = sub.add_parser("gateway", help="Boomi API Gateway objects")
    g.add_argument("object", choices=[*GATEWAY_OBJECTS, "deployment"])
    g.add_argument("op", choices=["list", "get", "create", "update", "delete", "usage", "call-count", "add-plan", "send-changes"])
    g.add_argument("id", nargs="?"); g.add_argument("--body"); g.add_argument("--filter", action="append")
    g.add_argument("--component-id"); g.add_argument("--environment-id"); g.add_argument("--plan-id")
    g.add_argument("--start"); g.add_argument("--end")

    c = sub.add_parser("acp", help="API Control Plane")
    c.add_argument("resource", choices=["env-check", "discovery", "job", *ACP_COLLECTIONS])
    c.add_argument("op", nargs="?", default="list")
    c.add_argument("id", nargs="?"); c.add_argument("target", nargs="?")
    c.add_argument("--body"); c.add_argument("--filter", action="append"); c.add_argument("--file"); c.add_argument("--version")
    c.add_argument("--deployment"); c.add_argument("--comment"); c.add_argument("--environment", action="append")
    c.add_argument("--policy-templates", action="store_true"); c.add_argument("--no-apis", action="store_true")
    c.add_argument("--no-components", action="store_true")

    m = sub.add_parser("cam", help="Cloud API Management")
    m.add_argument("resource", choices=["env-check", "domain", "service", "endpoint", "import", "package", "app", "key"])
    m.add_argument("op", nargs="?", default="list")
    m.add_argument("id", nargs="?"); m.add_argument("target", nargs="?")
    m.add_argument("--body"); m.add_argument("--description"); m.add_argument("--format", default="oas3", choices=["oas3", "swagger2"])
    m.add_argument("--public-domain"); m.add_argument("--create", action="store_true")
    m.add_argument("--package"); m.add_argument("--service"); m.add_argument("--endpoint")

    a = ap.parse_args()
    try:
        if a.cmd == "check":
            emit(check())
        elif a.cmd == "design":
            p = design(a.folder, a.platform)
            print(render_plan(p))
        elif a.cmd == "set":
            print(render_plan(set_override(a.folder, a.id, a.value)))
        elif a.cmd == "approve":
            jp, mp, _ = _plan_paths(a.folder)
            p = json.loads(jp.read_text(encoding="utf-8"))
            if p.get("blockers"):
                raise ApimError("not ready: " + " ".join(p["blockers"]))
            p["approved"] = True
            jp.write_text(json.dumps(p, indent=2), encoding="utf-8")
            _log(a.folder, "APIM plan approved")
            print("APIM plan approved")
        elif a.cmd == "openapi":
            print(f"Written: {openapi(a.folder)}")
        elif a.cmd == "apply":
            emit(apply(a.folder, a.env, a.consumer, a.component_id, a.dry_run), a.show)
        elif a.cmd == "gateway":
            if a.object == "deployment":
                if not (a.component_id and a.environment_id and a.plan_id):
                    raise ApimError("deployment add-plan needs --component-id --environment-id --plan-id")
            emit(cmd_gateway(a), a.show)
        elif a.cmd == "acp":
            emit(cmd_acp(a), a.show)
        elif a.cmd == "cam":
            emit(cmd_cam(a), a.show)
    except (ApimError, FileNotFoundError, KeyError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except requests.RequestException as e:
        print(f"ERROR: could not reach the API ({type(e).__name__}); check the URL, network / proxy and BOOMI_TIMEOUT", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
