"""
boomi_logs.py — fetch AtomSphere execution records and document-level logs for /debug.

Usage:
    python scripts/boomi_logs.py --component <component-id> [--execution-id <id>]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys

import requests

import boomi_common as common


def fetch_logs(component_id: str, execution_id: str | None) -> str:
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)

    if execution_id:
        url = f"{base_url}/api/rest/v1/{account_id}/ExecutionRecord/{execution_id}"
    else:
        url = f"{base_url}/api/rest/v1/{account_id}/ExecutionRecord/query"
        body = f'<QueryConfig><QueryFilter><expression operator="EQUALS" property="componentId">{component_id}</expression></QueryFilter></QueryConfig>'
        resp = requests.post(url, headers=headers, data=body, timeout=30)
        resp.raise_for_status()
        common.log_activity("boomi_logs", {"component_id": component_id, "mode": "query"})
        return resp.text

    resp = requests.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    common.log_activity("boomi_logs", {"component_id": component_id, "execution_id": execution_id})
    return resp.text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--component", required=True)
    parser.add_argument("--execution-id")
    args = parser.parse_args()

    try:
        text = fetch_logs(args.component, args.execution_id)
    except requests.HTTPError as e:
        print(f"[FAIL] Could not fetch logs: {e}", file=sys.stderr)
        return 1

    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
