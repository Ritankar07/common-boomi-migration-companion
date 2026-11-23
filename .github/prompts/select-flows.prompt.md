---
name: select-flows
description: "Architect selects which scored flows to migrate now; requires YES MIGRATE"
agent: agent
---

# /select-flows

## Goal
Let the architect choose a subset of the scored flows from `/analyze` for this migration
wave, and capture explicit confirmation before any blueprint work begins.

## Steps

1. Re-display the scored flow table from `.migration-staging/_inventory/analysis-report.md`
   (Flow | Score | Why), grouped by GREEN / AMBER / RED.
2. Ask the architect which flows / integrations to include in this wave. Suggest starting
   with GREEN for a first wave if the architect hasn't specified. Accept a selection by name,
   number, range ("1-4"), service/controller ("OrderController") or score ("ALL GREEN",
   "GREEN AND AMBER", "ALL except RED"). The unit is the integration (`MAIN_`): for
   microservices every endpoint, job and listener is numbered separately.
3. For each selected AMBER or RED flow, restate the specific risk from the analysis report
   so the architect is confirming with full knowledge of the gap.
4. Require the architect's next message to contain the literal phrase **`YES MIGRATE`**
   before proceeding. If it's absent, do not advance — ask again or offer to adjust the
   selection.
5. On confirmation, write the selected flow list to
   `.migration-staging/_inventory/selected-flows.md` with the score and rationale carried over.
6. Prompt: "Run `/migration-plan` to generate the migration blueprint for the selected flows."

## Notes
- This command does not touch Boomi or generate any component — selection + gate only.
