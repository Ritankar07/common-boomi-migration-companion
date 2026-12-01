"""
boomi_branch.py — manage AtomSphere Git-style branches for component version control.

Usage:
    python scripts/boomi_branch.py --list
    python scripts/boomi_branch.py --create <branch-name> --from <parent-branch-id>
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys

import requests

import boomi_common as common


def list_branches() -> str:
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)
    url = f"{base_url}/api/rest/v1/{account_id}/Branch/query"
    resp = requests.post(url, headers=headers, data="<QueryConfig/>", timeout=15)
    resp.raise_for_status()
    return resp.text


def create_branch(name: str, parent_branch_id: str) -> str:
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)
    url = f"{base_url}/api/rest/v1/{account_id}/Branch"
    body = f'<bns:Branch xmlns:bns="http://api.platform.boomi.com/" name="{name}" parentBranchId="{parent_branch_id}"/>'
    resp = requests.post(url, headers=headers, data=body, timeout=15)
    resp.raise_for_status()
    common.log_activity("boomi_branch", {"action": "create", "name": name, "parent": parent_branch_id})
    return resp.text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--create")
    parser.add_argument("--from", dest="from_branch")
    args = parser.parse_args()

    if args.list:
        print(list_branches())
        return 0
    if args.create:
        if not args.from_branch:
            print("--from <parent-branch-id> is required with --create", file=sys.stderr)
            return 1
        print(create_branch(args.create, args.from_branch))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
