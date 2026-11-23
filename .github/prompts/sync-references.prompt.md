---
name: sync-references
description: "Refresh the local copy of official Boomi reference material"
agent: agent
---

# /sync-references

## Goal
Keep `references/` current against the official Boomi component/shape reference material
(synced from the `boomi-integration` Agent Skill repository) so
`/analyze`, `/migration-plan`, and `/migrate` validate against up-to-date platform structures.

## Steps

1. Check `references/.last-sync` for the last sync date and source
   (`OfficialBoomi/boomi-integration @ main`).
2. Pull the current `references/` tree from that repository — `steps/`, `components/`,
   `guides/`, `platform_entities/`, and `BOOMI_THINKING.md` — replacing what's here.
3. Diff against the previous copy; summarize what changed (new/removed/renamed step or
   component reference files, structural changes within a file that affects an XML
   attribute `/migrate` relies on).
4. If any change affects an already-generated-but-not-yet-pushed component, flag it for
   re-validation before `/push`.
5. Update `references/.last-sync` with the current date and source.

## Notes
- Run this periodically, and always before a large `/migrate` batch, so generated
  components aren't built against stale platform assumptions.
