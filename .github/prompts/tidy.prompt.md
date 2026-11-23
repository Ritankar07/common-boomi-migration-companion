---
name: tidy
description: "Clean up workspace artifacts"
agent: agent
---

# /tidy

## Goal
Remove stale/intermediate files from `migration-output/<folder>/`, `.migration-staging/` and `.activity-log/` without
touching approved blueprints, pushed component records, or documentation.

## Steps

1. List candidates for cleanup: failed/superseded generation attempts, duplicate inventory
   runs, empty interface folders under `migration-output/` (never the root `.gitkeep`).
2. Confirm with the architect before deleting anything (never delete
   `MigrationPlan/blueprint*.md`, `component-registry.json`, `placeholders.json`,
   `logs/deploy-log.md`, `Documentations/`, or `TestCases/` without explicit
   confirmation).
3. Remove confirmed candidates.
4. Report what was removed and what was kept.

## Notes
- This command never touches anything already pushed/deployed to Boomi — local workspace
  cleanup only.
- It never touches the environment: `.venv/`, `.env`, `.vscode/`, `.github/` (prompts, skills,
  instructions) or `requirements.txt`. Environment problems are for `/setup-environment`.
