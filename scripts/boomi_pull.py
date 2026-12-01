"""
boomi_pull.py — fetch an existing AtomSphere component's XML by id, for /pull-component,
and verify a component's existence (used by /migrate's post-generation verification pass
and by /push before deciding create-vs-update).

Usage:
    python scripts/boomi_pull.py --component <component-id> --out migration-output/OrderFlow/components/Map1.xml
    python scripts/boomi_pull.py --verify --component <component-id>
    python scripts/boomi_pull.py --verify-flow OrderFlow          # verify every registered component
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys
from pathlib import Path

import requests

import boomi_common as common
import component_registry as registry


def pull_component(component_id: str) -> bytes:
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)

    url = f"{base_url}/api/rest/v1/{account_id}/Component/{component_id}"
    resp = requests.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    common.log_activity("boomi_pull", {"component_id": component_id, "status_code": resp.status_code})
    return resp.content


def verify_component(component_id: str) -> bool:
    """Lightweight existence check — a successful GET means it's really there, not just
    recorded in our local registry."""
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)
    url = f"{base_url}/api/rest/v1/{account_id}/Component/{component_id}"
    try:
        resp = requests.get(url, headers=headers, timeout=30)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def verify_flow(flow_name: str) -> dict:
    """Verify every component the registry believes was pushed for this flow. Returns a
    summary: which are confirmed present, which are missing, which were never pushed at all."""
    reg = registry.load_registry(flow_name)
    confirmed, missing, never_pushed = [], [], []

    for name, entry in reg.items():
        component_id = entry.get("component_id")
        if not component_id:
            never_pushed.append(name)
            continue
        ok = verify_component(component_id)
        registry.mark_verified(flow_name, name, ok)
        (confirmed if ok else missing).append(name)

    common.log_activity(
        "boomi_verify_flow",
        {"flow_name": flow_name, "confirmed": len(confirmed), "missing": len(missing), "never_pushed": len(never_pushed)},
    )
    return {"confirmed": confirmed, "missing": missing, "never_pushed": never_pushed}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--component", help="componentId to pull or verify")
    parser.add_argument("--out", type=Path, help="Where to write the pulled XML")
    parser.add_argument("--verify", action="store_true", help="Just check existence, don't write a file")
    parser.add_argument("--verify-flow", help="Verify every registered component for this flow name")
    args = parser.parse_args()

    if args.verify_flow:
        result = verify_flow(args.verify_flow)
        print(f"Confirmed in Boomi ({len(result['confirmed'])}): {result['confirmed']}")
        if result["missing"]:
            print(f"[FAIL] Registered but NOT found in Boomi ({len(result['missing'])}): {result['missing']}")
        if result["never_pushed"]:
            print(f"[WARN] Generated but never pushed ({len(result['never_pushed'])}): {result['never_pushed']}")
        return 1 if (result["missing"] or result["never_pushed"]) else 0

    if not args.component:
        print("Provide --component, or --verify-flow <flow-name>.", file=sys.stderr)
        return 1

    if args.verify:
        ok = verify_component(args.component)
        print(f"[{'OK' if ok else 'FAIL'}] componentId {args.component} {'exists' if ok else 'not found'} in Boomi")
        return 0 if ok else 1

    if not args.out:
        print("--out <path> is required when pulling (not just verifying) a component.", file=sys.stderr)
        return 1

    try:
        content = pull_component(args.component)
    except requests.HTTPError as e:
        print(f"[FAIL] Could not pull component {args.component}: {e}", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(content)
    print(f"[OK] Pulled component {args.component} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
