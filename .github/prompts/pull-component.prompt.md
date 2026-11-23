---
name: pull-component
description: "Pull an existing AtomSphere component for modification"
agent: agent
argument-hint: "<component-id-or-name>"
---

# /pull-component <component-id-or-name>

## Goal
Retrieve an existing Boomi component (previously migrated or hand-built) for local editing,
e.g. to fix a post-deployment issue without redoing the whole `/migrate` pipeline.

## Steps

1. Invoke `scripts/boomi_pull.py --component <id-or-name> --out <path>` to fetch the
   component XML.
2. Save it to the correct subfolder under `migration-output/<folder>/` for its component
   type (`processes/`, `connections/`, `profiles/`, `maps/`, `properties/` — see
   `boomi_common.COMPONENT_TYPE_SUBFOLDER`), inferring flow-name and type from the
   component's folder path/metadata if not given.
3. Register it in `component_registry.py` with `status="pushed"` and its real componentId
   if it isn't already tracked (a component pulled for the first time, migrated outside
   this workspace) so `/push` and `/migrate`'s dependency resolution see it correctly.
4. Offer `/mapping` if it's a Map component needing field-level changes, or hand off to
   direct editing for other shape types.
5. After edits, use `/push` to re-upload (it will update, not duplicate, since
   `boomi_push.py` detects the existing componentId).

## Notes
- Always pull before editing — never hand-edit a guessed/reconstructed version of a
  component that already exists in the account.
