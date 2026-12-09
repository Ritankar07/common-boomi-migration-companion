---
name: sync-references
description: "Refresh references/ from the official Boomi Companion repositories (bc-integration, bc-apim)"
agent: agent
argument-hint: "[path to bc-integration zip] [path to bc-apim zip]"
---

# /sync-references

## Goal
Keep `references/` current with the official Boomi Companion reference material so
`/analyze`, `/feasibility-study`, `/migration-plan`, `/migrate` and `/boomi-apim` check against
up-to-date platform structures:
- `OfficialBoomi/bc-integration` → `skills/boomi-integration/references/` → `references/`
- `OfficialBoomi/bc-apim` → `skills/boomi-api-gateway|boomi-api-control-plane|boomi-cloud-api-management/references/`
  → `references/apim/api-gateway|api-control-plane|cloud-api-management/`

## Steps

1. Read `references/.last-sync` for the last sync date, repositories and skill versions.
2. Get the sources. If the architect attached or named the downloaded `.zip` files (or
   extracted folders), use them; otherwise download from GitHub:
   ```
   python scripts/sync_references.py --bc-integration <zip-or-folder> --bc-apim <zip-or-folder> --dry-run
   python scripts/sync_references.py --download --dry-run
   ```
   Show the dry run: added / changed / removed files and the new skill versions.
3. Apply it (same command without `--dry-run`). Only Markdown references and the licences are
   copied; `references/README.md` and `references/migration-mapping/` are never touched, and
   the upstream bash scripts are not copied (the Python scripts here do that work).
4. Summarise what matters for this workspace: new or removed step / component references,
   and changes in a file that `/migrate` relies on for XML structure (process, map, profiles,
   connectors, Try/Catch, Process Route), or that `/boomi-apim` relies on (`references/apim/`).
   Read the upstream `CHANGELOG.md` entries since the previous version when available.
5. If a change affects components already generated but not yet pushed, flag them for
   re-validation before `/push`. If a new platform rule changes what may be pushed or how
   (for example certificate components or OAuth connections), say which script should enforce it.

## Notes
- Run this periodically, and always before a large `/migrate` batch.
- Downloads need network access to `codeload.github.com`; on a restricted network, download
  the two repositories as `.zip` in the browser and pass the files.
