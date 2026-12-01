"""
boomi_folder.py — resolve or create an AtomSphere folder by path (e.g. "IIB Migration/Wave1").

Usage:
    python scripts/boomi_folder.py --path "IIB Migration/Wave1" --create-if-missing
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys

import requests

import boomi_common as common


def resolve_or_create_folder(path_parts: list[str], create_if_missing: bool) -> str:
    config = common.load_config()
    base_url = common.api_base_url(config)
    account_id = config["BOOMI_ACCOUNT_ID"]
    headers = common.auth_headers(config)

    parent_id = None
    for part in path_parts:
        query_url = f"{base_url}/api/rest/v1/{account_id}/Folder/query"
        query_body = f'<QueryConfig><QueryFilter><expression operator="EQUALS" property="name">{part}</expression></QueryFilter></QueryConfig>'
        resp = requests.post(query_url, headers=headers, data=query_body, timeout=15)
        found_id = None
        if resp.status_code == 200 and "<id>" in resp.text:
            found_id = resp.text.split("<id>")[1].split("</id>")[0]

        if found_id:
            parent_id = found_id
            continue

        if not create_if_missing:
            raise RuntimeError(f"Folder '{part}' not found and --create-if-missing not set")

        create_url = f"{base_url}/api/rest/v1/{account_id}/Folder"
        create_body = f'<bns:Folder xmlns:bns="http://api.platform.boomi.com/" name="{part}" parentId="{parent_id or ""}" />'
        create_resp = requests.post(create_url, headers=headers, data=create_body, timeout=15)
        create_resp.raise_for_status()
        parent_id = create_resp.text.split("<id>")[1].split("</id>")[0]

    common.log_activity("boomi_folder", {"path": "/".join(path_parts), "folder_id": parent_id})
    return parent_id


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", required=True, help="Folder path, e.g. 'IIB Migration/Wave1'")
    parser.add_argument("--create-if-missing", action="store_true")
    args = parser.parse_args()

    try:
        folder_id = resolve_or_create_folder(args.path.split("/"), args.create_if_missing)
    except RuntimeError as e:
        print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    print(f"[OK] Folder '{args.path}' -> {folder_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
