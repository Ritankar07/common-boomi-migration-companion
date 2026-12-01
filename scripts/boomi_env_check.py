"""
boomi_env_check.py — verify Boomi credentials are present and (optionally) valid, without
ever revealing the token value.

Usage:
    python scripts/boomi_env_check.py
    python scripts/boomi_env_check.py --test-auth
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys

import requests

import boomi_common as common


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--test-auth",
        action="store_true",
        help="Also make a lightweight authenticated call to confirm the credentials work.",
    )
    args = parser.parse_args()

    try:
        config = common.load_config()
    except common.ConfigError as e:
        print(f"[FAIL] {e}")
        return 1

    print("[OK] Required environment variables are present:")
    for var in common.REQUIRED_VARS:
        value = config[var]
        display = common.redact(value) if "TOKEN" in var else value
        print(f"      {var} = {display}")

    optional_present = [
        v
        for v in [
            "BOOMI_TARGET_FOLDER",
            "BOOMI_ENVIRONMENT_ID_STG",
            "BOOMI_ENVIRONMENT_ID_PROD",
            "BOOMI_TEST_ATOM_ID",
        ]
        if v in config
    ]
    if optional_present:
        print("[OK] Optional variables also set:", ", ".join(optional_present))

    if not args.test_auth:
        print("\nRun with --test-auth to verify these credentials against the AtomSphere API.")
        return 0

    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    url = f"{base_url}/api/rest/v1/{account_id}/Account/{account_id}"
    try:
        resp = requests.get(url, headers=common.auth_headers(config), timeout=15)
    except requests.RequestException as e:
        print(f"[FAIL] Could not reach AtomSphere API: {e}")
        return 1

    if resp.status_code == 200:
        print(f"[OK] Authenticated successfully against account {account_id}.")
        common.log_activity("env_check", {"result": "success", "account": account_id})
        return 0
    else:
        print(f"[FAIL] Authentication check returned HTTP {resp.status_code}.")
        print("       Check BOOMI_USERNAME / BOOMI_API_TOKEN / BOOMI_ACCOUNT_ID.")
        common.log_activity(
            "env_check", {"result": "failure", "status_code": resp.status_code}
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
