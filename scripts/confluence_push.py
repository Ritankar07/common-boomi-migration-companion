"""
confluence_push.py — publish generated Markdown documentation to Confluence Cloud.

Usage:
    python scripts/confluence_push.py --file migration-output/OrderFlow/docs/tdd.md --title "OrderFlow TDD"
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import base64
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()


def push_page(file_path: Path, title: str) -> dict:
    base_url = os.environ.get("CONFLUENCE_BASE_URL")
    space_key = os.environ.get("CONFLUENCE_SPACE_KEY")
    user = os.environ.get("CONFLUENCE_USER")
    token = os.environ.get("CONFLUENCE_API_TOKEN")

    if not all([base_url, space_key, user, token]):
        raise RuntimeError(
            "Missing CONFLUENCE_BASE_URL / CONFLUENCE_SPACE_KEY / CONFLUENCE_USER / "
            "CONFLUENCE_API_TOKEN in .env"
        )

    body_markdown = file_path.read_text(encoding="utf-8")
    # Confluence Cloud REST API expects storage-format HTML; a full Markdown->storage-format
    # conversion is out of scope here — wrap as a code block as a safe minimum, or pipe
    # through a Markdown renderer before calling this if richer formatting is needed.
    body_html = f"<pre>{body_markdown}</pre>"

    auth = base64.b64encode(f"{user}:{token}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}", "Content-Type": "application/json"}
    url = f"{base_url}/wiki/rest/api/content"
    payload = {
        "type": "page",
        "title": title,
        "space": {"key": space_key},
        "body": {"storage": {"value": body_html, "representation": "storage"}},
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=30)
    resp.raise_for_status()
    return resp.json()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--title", required=True)
    args = parser.parse_args()

    try:
        result = push_page(args.file, args.title)
    except (RuntimeError, requests.HTTPError) as e:
        print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    print(f"[OK] Published '{args.title}' -> {result.get('_links', {}).get('base', '')}{result.get('_links', {}).get('webui', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
