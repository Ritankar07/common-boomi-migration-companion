"""
known_apps.py — well-known applications whose interface details are published by the vendor
or by Boomi, so a gap about them is looked up before it can stay a blocker.

A source project often leaves out what the Salesforce object looks like, which SAP BAPI or
IDoc a step uses, or how ServiceNow pages its results, because everyone can look it up. The
companion does the same: /analyze searches the local Boomi references first, then the vendor's
and Boomi's official documentation on the web, and records what it found with its source.
Only an official source counts (the vendor's documentation domains or Boomi's); blogs,
forums and Q&A sites do not.

Used by build_readiness.py (detect / allowed_source) and by the /analyze and /migration-plan
prompts (the queries and pages to search).

    python scripts/known_apps.py list
    python scripts/known_apps.py detect --text "activity com.tibco.plugin.sap.SAPRequestReply not recognised"
    python scripts/known_apps.py check-source --app SAP --url https://help.sap.com/docs/...
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from urllib.parse import urlparse

# Boomi's own documentation always counts as an official source.
BOOMI_DOMAINS = ["help.boomi.com", "developer.boomi.com", "boomi.com", "community.boomi.com"]

# name, regex on the lower-cased finding, vendor documentation domains, entry pages,
# local Boomi references (relative to references/)
APPS: list[dict] = [
    {"app": "Salesforce", "rx": r"salesforce|\bsforce\b|com\.sforce|\bsoql\b|\bsfdc\b|force\.com",
     "domains": ["developer.salesforce.com", "help.salesforce.com", "salesforce.com"],
     "pages": ["https://developer.salesforce.com/docs/atlas.en-us.api.meta/api/",
               "https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/"],
     "refs": ["components/salesforce_connection_component.md", "components/salesforce_connector_operation_component.md"]},
    {"app": "SAP", "rx": r"\bsap\b|\bsap[._/-]|\bbapi\b|\bidoc\b|\bjco\b|\brfc\b|s/4 ?hana|\becc6?\b|\bsapjco",
     "domains": ["help.sap.com", "api.sap.com", "learning.sap.com"],
     "pages": ["https://api.sap.com/", "https://help.sap.com/docs/"],
     "refs": ["components/boomi_for_sap_connection_component.md", "components/boomi_for_sap_connector_operation_component.md",
              "platform_entities/boomi_for_sap.md", "guides/edi_sap_patterns.md"]},
    {"app": "SAP SuccessFactors", "rx": r"successfactors|\bsfsf\b",
     "domains": ["help.sap.com", "api.sap.com"],
     "pages": ["https://api.sap.com/products/SAPSuccessFactors/apis/all"], "refs": []},
    {"app": "ServiceNow", "rx": r"servicenow|service-now",
     "domains": ["docs.servicenow.com", "developer.servicenow.com", "servicenow.com"],
     "pages": ["https://developer.servicenow.com/dev.do#!/reference/api/latest/rest/"], "refs": []},
    {"app": "Workday", "rx": r"\bworkday\b",
     "domains": ["doc.workday.com", "community.workday.com", "workday.com"],
     "pages": ["https://community.workday.com/sites/default/files/file-hosting/productionapi/index.html"], "refs": []},
    {"app": "NetSuite", "rx": r"netsuite|suitetalk|suiteql|suitescript",
     "domains": ["docs.oracle.com", "system.netsuite.com"],
     "pages": ["https://docs.oracle.com/en/cloud/saas/netsuite/"], "refs": []},
    {"app": "Oracle", "rx": r"oracle e-?business|\boracle ebs\b|oracle fusion|oracle erp|oracle apps",
     "domains": ["docs.oracle.com"], "pages": ["https://docs.oracle.com/en/applications/"], "refs": []},
    {"app": "Microsoft Dynamics 365", "rx": r"dynamics 365|dynamics crm|\bd365\b|dataverse",
     "domains": ["learn.microsoft.com"], "pages": ["https://learn.microsoft.com/en-us/power-apps/developer/data-platform/webapi/overview"], "refs": []},
    {"app": "Microsoft 365", "rx": r"sharepoint|microsoft graph|graph\.microsoft|office ?365|outlook|onedrive|teams webhook",
     "domains": ["learn.microsoft.com"], "pages": ["https://learn.microsoft.com/en-us/graph/api/overview"], "refs": []},
    {"app": "Azure", "rx": r"azure (service bus|blob|storage|event hub|functions|sql|cosmos)|servicebus\.windows|blob\.core\.windows",
     "domains": ["learn.microsoft.com"], "pages": ["https://learn.microsoft.com/en-us/azure/"], "refs": []},
    {"app": "AWS", "rx": r"amazon s3|\baws\b|\bs3 bucket|\bsqs\b|\bsns\b|dynamodb|kinesis|amazonaws",
     "domains": ["docs.aws.amazon.com", "aws.amazon.com"], "pages": ["https://docs.aws.amazon.com/"], "refs": []},
    {"app": "Google Cloud", "rx": r"bigquery|google sheets|google drive|pub/sub|googleapis",
     "domains": ["cloud.google.com", "developers.google.com"], "pages": ["https://cloud.google.com/docs"], "refs": []},
    {"app": "Snowflake", "rx": r"snowflake", "domains": ["docs.snowflake.com"],
     "pages": ["https://docs.snowflake.com/"], "refs": []},
    {"app": "Shopify", "rx": r"shopify", "domains": ["shopify.dev"], "pages": ["https://shopify.dev/docs/api"], "refs": []},
    {"app": "Stripe", "rx": r"\bstripe\b", "domains": ["docs.stripe.com", "stripe.com"],
     "pages": ["https://docs.stripe.com/api"], "refs": []},
    {"app": "HubSpot", "rx": r"hubspot", "domains": ["developers.hubspot.com"],
     "pages": ["https://developers.hubspot.com/docs/api/overview"], "refs": []},
    {"app": "Zendesk", "rx": r"zendesk", "domains": ["developer.zendesk.com"],
     "pages": ["https://developer.zendesk.com/api-reference/"], "refs": []},
    {"app": "Atlassian", "rx": r"\bjira\b|confluence api|atlassian", "domains": ["developer.atlassian.com"],
     "pages": ["https://developer.atlassian.com/cloud/jira/platform/rest/v3/"], "refs": []},
    {"app": "Slack", "rx": r"\bslack\b", "domains": ["api.slack.com", "docs.slack.dev"],
     "pages": ["https://api.slack.com/methods"], "refs": []},
    {"app": "Coupa", "rx": r"\bcoupa\b", "domains": ["compass.coupa.com"],
     "pages": ["https://compass.coupa.com/en-us/products/product-documentation/integration-technical-documentation"], "refs": []},
    {"app": "SAP Concur", "rx": r"\bconcur\b", "domains": ["developer.concur.com"],
     "pages": ["https://developer.concur.com/api-reference/"], "refs": []},
    {"app": "Twilio", "rx": r"twilio", "domains": ["twilio.com"], "pages": ["https://www.twilio.com/docs/usage/api"], "refs": []},
    {"app": "Zoho", "rx": r"\bzoho\b", "domains": ["zoho.com"], "pages": ["https://www.zoho.com/developer/rest-api.html"], "refs": []},
    {"app": "Box", "rx": r"\bbox\.com\b|box api", "domains": ["developer.box.com"],
     "pages": ["https://developer.box.com/reference/"], "refs": []},
    {"app": "Apache Kafka", "rx": r"\bkafka\b", "domains": ["kafka.apache.org", "docs.confluent.io"],
     "pages": ["https://kafka.apache.org/documentation/"], "refs": ["components/event_streams_connection_component.md"]},
    {"app": "IBM MQ", "rx": r"\bibm mq\b|websphere mq|\bmqseries\b|com\.ibm\.mq", "domains": ["ibm.com"],
     "pages": ["https://www.ibm.com/docs/en/ibm-mq"], "refs": []},
    {"app": "NATS", "rx": r"\bnats\b|io\.nats", "domains": ["docs.nats.io"], "pages": ["https://docs.nats.io/"], "refs": []},
]

# Gap categories that are about the project's own existence or structure: no vendor page can
# answer them, so they are never looked up.
NOT_LOOKED_UP = {"missing-source", "unreachable-flow", "recursion", "no-business-logic", "unassigned-mapping",
                 "missing-mapping-file"}

_COMPILED = [(a, re.compile(a["rx"])) for a in APPS]


def detect(text: str) -> list[dict]:
    """Every known application named in a finding, first mention first."""
    t = text.lower()
    hits = []
    for a, rx in _COMPILED:
        m = rx.search(t)
        if m:
            hits.append((m.start(), a))
    hits.sort(key=lambda x: x[0])
    seen, out = set(), []
    for _, a in hits:
        if a["app"] not in seen:
            seen.add(a["app"])
            out.append(a)
    return out


def subject_of(finding: str) -> str:
    """The searchable name in a finding: 'com.tibco.plugin.sap.SAPRequestResponseActivity' ->
    'SAPRequestResponse'; 'PricingLib.Processes.GetPrice' -> 'GetPrice'."""
    quoted = re.findall(r"'([^']+)'", finding)
    if not quoted:
        return ""
    last = [x for x in re.split(r"[./:\\#]", quoted[0]) if x]
    s = last[-1] if last else quoted[0]
    return re.sub(r"Activity$", "", s) or s


def lookup_plan(finding: str, category: str) -> dict | None:
    """What to search for a gap, or None when it isn't about a known application."""
    if category in NOT_LOOKED_UP:
        return None
    apps = detect(finding)
    if not apps:
        return None
    subj = subject_of(finding)
    names = [a["app"] for a in apps]
    queries = []
    for a in apps[:2]:
        base = f"{a['app']} {subj}".strip()
        queries.append(f"{base} API documentation site:{a['domains'][0]}")
        queries.append(f"Boomi {a['app']} connector {subj}".strip() + " site:help.boomi.com")
    return {"apps": names,
            "references": [r for a in apps for r in a["refs"]],
            "pages": [p for a in apps for p in a["pages"]] + ["https://help.boomi.com/"],
            "official_domains": sorted({d for a in apps for d in a["domains"]} | set(BOOMI_DOMAINS)),
            "queries": queries}


def allowed_source(url: str, apps: list[str] | None = None) -> bool:
    """True when the URL is on an official documentation domain (the vendor's, for the given
    apps, or any known vendor's when apps is None; Boomi's always), or a local reference."""
    if url.startswith("references/") or url.startswith("references\\"):
        return True
    host = (urlparse(url).hostname or "").lower()
    if urlparse(url).scheme not in ("http", "https") or not host:
        return False
    domains = set(BOOMI_DOMAINS)
    for a in APPS:
        if apps is None or a["app"] in apps:
            domains.update(a["domains"])
    return any(host == d or host.endswith("." + d) for d in domains)


def main() -> int:
    ap = argparse.ArgumentParser(description="Known applications and their official documentation")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    d = sub.add_parser("detect"); d.add_argument("--text", required=True); d.add_argument("--category", default="")
    c = sub.add_parser("check-source"); c.add_argument("--url", required=True); c.add_argument("--app", action="append")
    a = ap.parse_args()
    if a.cmd == "list":
        for x in APPS:
            print(f"{x['app']:<24} {', '.join(x['domains'])}")
        return 0
    if a.cmd == "detect":
        print(json.dumps(lookup_plan(a.text, a.category), indent=2))
        return 0
    ok = allowed_source(a.url, a.app)
    print("[OK] official source" if ok else "[FAIL] not an official documentation source")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
