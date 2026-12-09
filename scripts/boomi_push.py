"""
boomi_push.py — create or update a Boomi component from generated XML via the AtomSphere
Component Object API. Never deploys — design-time only.

Two ways to use it:

1. Direct (original interface, still fully supported):
   python scripts/boomi_push.py --component migration-output/OrderFlow/components/Map1.xml --folder <folder-guid>
   python scripts/boomi_push.py --component ... --folder ... --update-id <existing-component-id>

2. Registry-aware (used by /migrate and /push so the correct componentId is always used,
   and so a flow's whole set of pending components can be pushed in one go):
   python scripts/boomi_push.py --flow-name OrderFlow --folder <folder-guid> --pending
   python scripts/boomi_push.py --flow-name OrderFlow --folder <folder-guid> --new-only
   python scripts/boomi_push.py --flow-name OrderFlow --folder <folder-guid> --changed-only
   python scripts/boomi_push.py --flow-name OrderFlow --folder <folder-guid> --component-name OrderFlow_Process

   In registry-aware mode, an existing componentId recorded in
   migration-output/<flow>/component-registry.json is used automatically to update rather
   than create a duplicate, and the registry is updated with the result.
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import re
import sys
from pathlib import Path

import requests

import boomi_common as common
import component_registry as registry


def _extract_component_id(response_text: str) -> str | None:
    m = re.search(r'componentId="([^"]+)"', response_text)
    if m:
        return m.group(1)
    m = re.search(r"<(?:\w+:)?componentId>([^<]+)</(?:\w+:)?componentId>", response_text)
    return m.group(1) if m else None


def refusal_reason(body: bytes) -> str | None:
    """Components the platform rules say must never be pushed from here
    (references/components/certificate_component.md, rest_connection_component.md)."""
    text = body.decode("utf-8", errors="replace")
    root = re.search(r"<(?:\w+:)?Component\b[^>]*>", text)
    if root and re.search(r'\btype="certificate"', root.group(0)):
        return ("certificate components are uploaded by a user in the Boomi UI, never created or pushed "
                "from generated XML")
    if re.search(r'<OAuth2Config\b', text):
        return ("OAuth 2.0 connections are created by a user in the Boomi UI and found through connection "
                "discovery; a generated or pulled OAuth connection is never pushed (its clientSecret would "
                "be overwritten)")
    return None


def push_component(component_path: Path, folder_id: str, existing_component_id: str | None = None) -> dict:
    body = component_path.read_bytes()
    reason = refusal_reason(body)
    if reason:
        result = {"component_file": str(component_path), "folder_id": folder_id,
                  "action": "refused", "status_code": 0, "success": False,
                  "component_id": existing_component_id, "error": reason}
        common.log_activity("boomi_push", result)
        print(f"REFUSED {component_path.name}: {reason}", file=sys.stderr)
        return result
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)

    if existing_component_id:
        url = f"{base_url}/api/rest/v1/{account_id}/Component/{existing_component_id}/update"
        action = "update"
    else:
        url = f"{base_url}/api/rest/v1/{account_id}/Component"
        action = "create"

    resp = requests.post(url, headers=headers, data=body, timeout=30)

    result = {
        "component_file": str(component_path),
        "folder_id": folder_id,
        "action": action,
        "status_code": resp.status_code,
        "success": resp.status_code in (200, 201),
        "component_id": existing_component_id or _extract_component_id(resp.text),
    }
    common.log_activity("boomi_push", {k: v for k, v in result.items() if k != "component_file"} | {"component_file": result["component_file"]})
    return result


def push_for_flow(flow_name: str, folder_id: str, component_names: list[str]) -> list[dict]:
    """Registry-aware push for one or more named components belonging to a flow."""
    flow_dir = common.flow_output_dir(flow_name, ensure=False)
    results = []
    for name in component_names:
        entry = registry.load_registry(flow_name).get(name)
        if not entry or "local_file" not in entry:
            results.append({"component_name": name, "success": False, "error": "not found in registry — run /migrate first"})
            continue
        component_path = flow_dir / entry["local_file"]
        if not component_path.exists():
            results.append({"component_name": name, "success": False, "error": f"local file missing: {component_path}"})
            continue

        existing_id = entry.get("component_id") if entry.get("status") != "new" else None
        result = push_component(component_path, folder_id, existing_id)
        result["component_name"] = name

        if result["success"] and result["component_id"]:
            registry.mark_pushed(flow_name, name, result["component_id"])
        results.append(result)
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--component", type=Path, help="Direct mode: path to a component XML file")
    parser.add_argument("--folder", required=True, help="Target AtomSphere folder GUID")
    parser.add_argument("--update-id", help="Direct mode: existing componentId to update instead of creating new")

    parser.add_argument("--flow-name", help="Registry-aware mode: flow name under migration-output/")
    parser.add_argument("--component-name", help="Registry-aware mode: push one named component")
    parser.add_argument("--pending", action="store_true", help="Registry-aware mode: push all new + changed components for --flow-name")
    parser.add_argument("--new-only", action="store_true", help="Registry-aware mode: push only components never pushed before")
    parser.add_argument("--changed-only", action="store_true", help="Registry-aware mode: push only components changed since last push")
    args = parser.parse_args()

    # --- Direct mode ---
    if args.component:
        if not args.component.exists():
            print(f"Component file not found: {args.component}", file=sys.stderr)
            return 1
        result = push_component(args.component, args.folder, args.update_id)
        if result["success"]:
            print(f"[OK] {result['action']} succeeded for {args.component.name} (HTTP {result['status_code']}, componentId={result['component_id']})")
            return 0
        print(f"[FAIL] {result['action']} failed for {args.component.name} (HTTP {result['status_code']})")
        return 1

    # --- Registry-aware mode ---
    if not args.flow_name:
        print("Provide either --component (direct mode) or --flow-name (registry-aware mode).", file=sys.stderr)
        return 1

    if args.component_name:
        names = [args.component_name]
    elif args.pending:
        names = registry.pending_components(args.flow_name)
    elif args.new_only:
        names = registry.new_only(args.flow_name)
    elif args.changed_only:
        names = registry.changed_only(args.flow_name)
    else:
        print("Registry-aware mode requires one of --component-name / --pending / --new-only / --changed-only.", file=sys.stderr)
        return 1

    if not names:
        print(f"Nothing to push for flow '{args.flow_name}' with the selected filter.")
        return 0

    results = push_for_flow(args.flow_name, args.folder, names)
    failures = [r for r in results if not r.get("success")]
    for r in results:
        status = "OK" if r.get("success") else "FAIL"
        print(f"[{status}] {r.get('component_name')} -> componentId={r.get('component_id', r.get('error'))}")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
