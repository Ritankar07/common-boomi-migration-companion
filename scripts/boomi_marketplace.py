"""
boomi_marketplace.py — search Boomi Marketplace for existing connectors/accelerators before
hand-migrating a JavaCompute node or external connector.

Usage:
    python scripts/boomi_marketplace.py --search "SAP IDoc"
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys

import requests

import boomi_common as common

MARKETPLACE_SEARCH_URL = "https://marketplace.boomi.com/api/search"  # public catalog search


def search_marketplace(term: str) -> list[dict]:
    try:
        resp = requests.get(MARKETPLACE_SEARCH_URL, params={"q": term}, timeout=15)
        resp.raise_for_status()
        return resp.json().get("results", [])
    except requests.RequestException as e:
        print(f"[WARN] Marketplace search failed ({e}); falling back to manual check recommendation.", file=sys.stderr)
        return []


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--search", required=True)
    args = parser.parse_args()

    results = search_marketplace(args.search)
    common.log_activity("boomi_marketplace_search", {"term": args.search, "result_count": len(results)})

    if not results:
        print(f"No Marketplace listings found for '{args.search}'. Consider a Connector Shape or Custom Extension.")
        return 0

    for r in results:
        print(f"- {r.get('name')}: {r.get('description', '')}  ({r.get('installCommand', 'see Marketplace UI')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
