"""
scaffold.py — create one migration-output/<folder>/ structure by hand (normally /migrate Step 0
does this via `output_layout.py step0`). Kept for manual/recovery use only.

Usage:
    python scripts/scaffold.py --folder OrderMgmt_CustomerOrder
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import sys

import boomi_common as common


def scaffold_flow(folder: str) -> None:
    d = common.create_output_structure(folder)
    common.log_activity("scaffold", {"flow_name": folder, "path": str(d)})
    print(f"[OK] Created {d} with {', '.join(common.OUTPUT_SUBFOLDERS)}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", "--flow-name", dest="folder", required=True)
    args = parser.parse_args()
    scaffold_flow(args.folder)
    return 0


if __name__ == "__main__":
    sys.exit(main())
