"""
boomi_undeploy.py — remove a deployed package from an environment (manual rollback tool;
not invoked automatically by /deploy).

Usage:
    python scripts/boomi_undeploy.py --deployment-id <deployed-package-id>
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys

import requests

import boomi_common as common


def undeploy(deployment_id: str) -> dict:
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)

    url = f"{base_url}/api/rest/v1/{account_id}/DeployedPackage/{deployment_id}"
    resp = requests.delete(url, headers=headers, timeout=30)

    result = {"deployment_id": deployment_id, "status_code": resp.status_code, "success": resp.status_code in (200, 204)}
    common.log_activity("boomi_undeploy", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--deployment-id", required=True)
    args = parser.parse_args()

    result = undeploy(args.deployment_id)
    print(f"[{'OK' if result['success'] else 'FAIL'}] Undeploy {args.deployment_id} (HTTP {result['status_code']})")
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
