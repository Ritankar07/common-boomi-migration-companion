"""
boomi_deploy.py — package and deploy a pushed Boomi component to a target environment,
then poll deployment status rather than trusting the initial response code.

Usage:
    python scripts/boomi_deploy.py --component-id <id> --environment <environment-id>
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys
import time

import requests

import boomi_common as common


def deploy(component_id: str, environment_id: str, poll_seconds: int = 5, max_polls: int = 12) -> dict:
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)

    payload = f"""<bns:DeployedPackage xmlns:bns="http://api.platform.boomi.com/">
  <bns:componentId>{component_id}</bns:componentId>
  <bns:environmentId>{environment_id}</bns:environmentId>
</bns:DeployedPackage>"""

    url = f"{base_url}/api/rest/v1/{account_id}/DeployedPackage"
    resp = requests.post(url, headers=headers, data=payload, timeout=30)

    result = {
        "component_id": component_id,
        "environment_id": environment_id,
        "initial_status_code": resp.status_code,
        "verified": False,
    }

    if resp.status_code not in (200, 201):
        common.log_activity("boomi_deploy", result)
        return result

    # Poll deployment status rather than trusting the create response alone.
    status_url = f"{base_url}/api/rest/v1/{account_id}/DeployedPackage/query"
    for _ in range(max_polls):
        time.sleep(poll_seconds)
        status_resp = requests.post(
            status_url,
            headers=headers,
            data=f'<QueryConfig><QueryFilter><expression operator="EQUALS" property="componentId">{component_id}</expression></QueryFilter></QueryConfig>',
            timeout=15,
        )
        if status_resp.status_code == 200 and "active" in status_resp.text.lower():
            result["verified"] = True
            break

    common.log_activity("boomi_deploy", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--component-id", required=True)
    parser.add_argument("--environment", required=True)
    args = parser.parse_args()

    result = deploy(args.component_id, args.environment)
    if result["verified"]:
        print(f"[OK] Deployment verified for component {args.component_id} to environment {args.environment}")
        return 0
    print(f"[FAIL] Deployment not verified (initial HTTP {result['initial_status_code']}).")
    # Report what the Platform API shows instead of sending anyone to the UI.
    try:
        import boomi_platform as bp
        rows = bp.deployments(bp.Platform(), args.component_id, args.environment)
        if rows:
            print("       Active deployments found by the DeployedPackage query:")
            for r in rows:
                print(f"       - {r['deploymentId']}  package {r['packageVersion']}  deployed {r['deployedDate']}")
        else:
            print("       The DeployedPackage query shows no active deployment of this component in that environment.")
    except Exception as e:  # noqa: BLE001  (diagnostics only; the deploy result stays FAIL)
        print(f"       Deployment query failed: {e}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
