#!/usr/bin/env python3
"""
export_postman.py
------------------
Generates or regenerates a Postman Collection v2.1.0 JSON file from the
test case data files in a migration-output/[IntegrationName]/TestCases/ folder.

Run this to refresh the Postman collection after test cases are edited,
or to convert an existing test-cases folder to Postman format.

Usage:
  # Generate Postman collection for one API
  python scripts/export_postman.py \\
    --folder migration-output/[IntegrationName]/TestCases/ClaimsController_API_GET_Policy/

  # Generate for every API test folder in every migration-output/<folder>/TestCases/
  python scripts/export_postman.py --all

Each API test folder must contain api.json  {"method": "POST", "path": "/api/v1/orders/{id}"}
(written by /unittest from the IR) plus test-data-positive/negative/edge.json. Nothing is
guessed: a folder without api.json or without test data is reported and skipped.

  # Override collection name
  python scripts/export_postman.py \\
    --folder migration-output/[IntegrationName]/TestCases/ClaimsController_API_GET_Policy/ \\
    --name "Claims Service Regression Suite"

The generated file is saved as:
  [folder]/[APIName]_POSTMAN_COLLECTION.json

Import into Postman: Import → Upload Files → select the .json file
Then set Collection Variables: baseUrl and accessToken before running.
"""

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
OUTPUT_ROOT  = PROJECT_ROOT / "migration-output"


# ─── Postman collection builder ───────────────────────────────────────────────

def make_collection_skeleton(name: str, description: str) -> dict:
    return {
        "info": {
            "name": name,
            "description": description,
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
            "_postman_id": f"boomi-migration-{datetime.now().strftime('%Y%m%d%H%M%S')}"
        },
        "variable": [
            {"key": "baseUrl",     "value": "", "type": "string",
             "description": "API base URL — e.g. https://api.company.com"},
            {"key": "accessToken", "value": "", "type": "string",
             "description": "Entra ID Bearer token (without 'Bearer ' prefix)"},
            {"key": "tenantId",    "value": "", "type": "string",
             "description": "Azure AD Tenant ID (for token generation)"},
        ],
        "auth": {
            "type": "bearer",
            "bearer": [{"key": "token", "value": "{{accessToken}}", "type": "string"}]
        },
        "item": [
            {"name": "Positive Tests", "item": []},
            {"name": "Negative Tests", "item": []},
            {"name": "Edge Cases",     "item": []},
        ]
    }


def build_request(tc: dict, base_path: str, method: str) -> dict:
    """Convert a test case dict into a Postman request item."""
    tc_id  = tc.get("id", "TC_???")
    name   = tc.get("description", "Unnamed test")
    status = tc.get("expected_status", 200)
    body   = tc.get("request_body")
    params = tc.get("query_params", {})
    path   = tc.get("path_override", base_path)
    token  = tc.get("auth_token", "{{accessToken}}")

    # Parse URL
    url_raw = f"{{{{baseUrl}}}}{path}"
    url_parts = [p for p in path.split("/") if p]

    headers = []
    if token:
        headers.append({
            "key": "Authorization",
            "value": f"Bearer {token}",
            "type": "text",
            "disabled": not bool(token)
        })
    headers.append({"key": "Content-Type", "value": "application/json", "type": "text"})
    if tc.get("extra_headers"):
        for k, v in tc["extra_headers"].items():
            headers.append({"key": k, "value": v, "type": "text"})

    request: dict = {
        "method": method.upper(),
        "header": headers,
        "url": {
            "raw": url_raw,
            "host": ["{{baseUrl}}"],
            "path": url_parts,
        }
    }

    if params:
        request["url"]["query"] = [{"key": k, "value": str(v)} for k, v in params.items()]

    if body is not None and method.upper() in ("POST", "PUT", "PATCH"):
        request["body"] = {
            "mode": "raw",
            "raw": json.dumps(body, indent=2),
            "options": {"raw": {"language": "json"}}
        }

    # Build test assertions
    assertions = [
        f"pm.test('{tc_id}: Status is {status}', function() {{",
        f"    pm.response.to.have.status({status});",
        "});",
        "",
        f"pm.test('{tc_id}: Response time < 5000ms', function() {{",
        "    pm.expect(pm.response.responseTime).to.be.below(5000);",
        "});",
    ]

    # For successful responses, also validate structure
    if 200 <= status < 300:
        expected = tc.get("expected_fields", [])
        if expected:
            assertions += [
                "",
                f"pm.test('{tc_id}: Response has expected fields', function() {{",
                "    var json = pm.response.json();",
            ]
            for field in expected:
                assertions.append(f"    pm.expect(json.{field}).to.exist;")
            assertions.append("});")

    # For 4xx, validate there is an error body
    if 400 <= status < 500:
        assertions += [
            "",
            f"pm.test('{tc_id}: Error response has message', function() {{",
            "    var json = pm.response.json();",
            "    pm.expect(json.message || json.error || json.detail).to.exist;",
            "});",
        ]

    event = [{
        "listen": "test",
        "script": {
            "exec": assertions,
            "type": "text/javascript"
        }
    }]

    return {
        "name": f"{tc_id} - {name}",
        "request": request,
        "response": [],
        "event": event
    }


def load_test_data(folder: Path) -> tuple[list, list, list]:
    """Load test case data from the three JSON files."""
    def load(filename: str) -> list:
        f = folder / filename
        if f.exists():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                return data if isinstance(data, list) else data.get("tests", [])
            except Exception as e:
                print(f"  ⚠️  Could not parse {filename}: {e}")
        return []

    return (
        load("test-data-positive.json"),
        load("test-data-negative.json"),
        load("test-data-edge.json"),
    )


def api_definition(folder: Path) -> tuple[str, str]:
    """Method and path from <folder>/api.json (written by /unittest from the source IR)."""
    f = folder / "api.json"
    if not f.exists():
        raise FileNotFoundError(f"{f} missing — /unittest writes it with the endpoint's method and path")
    d = json.loads(f.read_text(encoding="utf-8"))
    if not d.get("method") or not d.get("path"):
        raise ValueError(f"{f} must contain 'method' and 'path'")
    return d["method"].upper(), d["path"]


def build_collection(folder: Path, collection_name: str | None = None) -> dict:
    folder_name = folder.name
    method, base_path = api_definition(folder)

    name = collection_name or f"{folder_name} - Test Suite"
    desc = (f"Regression test suite generated by Common Boomi Migration Companion.\n"
            f"Source folder: {folder_name}\n"
            f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
            "Set Collection Variables baseUrl and accessToken before running.")

    collection = make_collection_skeleton(name, desc)
    positive_folder = collection["item"][0]
    negative_folder = collection["item"][1]
    edge_folder     = collection["item"][2]

    pos_data, neg_data, edge_data = load_test_data(folder)

    if not pos_data and not neg_data and not edge_data:
        raise FileNotFoundError(f"no test-data-*.json in {folder.name}/ — run /unittest first (no placeholder collections are generated)")

    for tc in pos_data:
        positive_folder["item"].append(build_request(tc, base_path, method))

    for tc in neg_data:
        negative_folder["item"].append(build_request(tc, base_path, method))

    for tc in edge_data:
        edge_folder["item"].append(build_request(tc, base_path, method))

    return collection


def save_collection(collection: dict, folder: Path) -> Path:
    folder_name = folder.name
    out_path = folder / f"{folder_name}_POSTMAN_COLLECTION.json"
    out_path.write_text(json.dumps(collection, indent=2), encoding="utf-8")
    return out_path


def process_folder(folder: Path, name: str | None):
    print(f"\n  📁 {folder.name}")
    try:
        collection = build_collection(folder, name)
    except (FileNotFoundError, ValueError) as e:
        print(f"     ⚠️  skipped: {e}")
        return None

    total = sum(len(f["item"]) for f in collection["item"])
    print(f"     Tests: {total} ({len(collection['item'][0]['item'])} positive, "
          f"{len(collection['item'][1]['item'])} negative, "
          f"{len(collection['item'][2]['item'])} edge)")

    out = save_collection(collection, folder)
    print(f"     Saved: {out.name}")
    return out


def main():
    parser = argparse.ArgumentParser(
        description="Generate Postman Collection from test case data files"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--folder", help="Path to one API test-cases folder")
    group.add_argument("--all",    action="store_true",
                       help="Generate collections for all API folders in migration-output/[IntegrationName]/TestCases/")
    parser.add_argument("--name", help="Override collection name (single folder mode only)")

    args = parser.parse_args()

    print(f"\n{'='*60}")
    print(f"  📮 Postman Collection Generator")
    print(f"{'='*60}")

    outputs = []

    if args.folder:
        folder = Path(args.folder).resolve()
        if not folder.is_dir():
            print(f"  ❌ Folder not found: {folder}")
            sys.exit(1)
        out = process_folder(folder, args.name)
        if out:
            outputs.append(out)

    elif args.all:
        folders = sorted(f for f in OUTPUT_ROOT.glob("*/TestCases/*") if f.is_dir() and (f / "api.json").exists())
        if not folders:
            print(f"  ❌ No API test folders (with api.json) under {OUTPUT_ROOT}/*/TestCases/")
            sys.exit(1)
        for folder in folders:
            out = process_folder(folder, None)
            if out:
                outputs.append(out)

    print(f"\n{'='*60}")
    print(f"  ✅ {len(outputs)} collection(s) generated")
    print()
    print("  TO IMPORT INTO POSTMAN:")
    print("  1. Open Postman")
    print("  2. Click Import → Upload Files")
    for out in outputs:
        print(f"  3. Select: {out}")
    print("  4. Set Collection Variables:")
    print("       baseUrl     = your API gateway URL")
    print("       accessToken = a valid Entra ID Bearer token")
    print("  5. Click Run Collection")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
