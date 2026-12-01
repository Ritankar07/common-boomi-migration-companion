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
2. **Propose the wave; don't ask an open question.** If the architect's message (or the command
   argument) names a selection, use it. Otherwise the default wave is **every integration that is
   not BLOCKED in the gap report and not RED** — the standard practice of migrating what can be
   built completely first. Show it as a numbered list. The architect either confirms it or
   replies with a different selection in the same message as `YES MIGRATE`, by name, number,
   range ("1-4"), service/controller ("OrderController") or score ("ALL GREEN",
   "GREEN AND AMBER", "ALL except RED"). The unit is the integration (`MAIN_`): for
   microservices every endpoint, job and listener is numbered separately. BLOCKED integrations
   may be selected too: they are planned as "Not built - information needed" and get built once
   `MODIFY PLAN` supplies the missing information.
3. For each selected AMBER or RED flow, restate the specific risk from the analysis report
   so the architect is confirming with full knowledge of the gap.
4. Require the architect's next message to contain the literal phrase **`YES MIGRATE`**
   before proceeding (`YES MIGRATE` alone = the proposed wave; `YES MIGRATE 1-3, 5` = that
   selection). If it's absent, do not advance; show the proposal again.
5. On confirmation, write the selected flow list to
   `.migration-staging/_inventory/selected-flows.md` with the score and rationale carried over.
6. Prompt: "Run `/migration-plan` to generate the migration blueprint for the selected flows."

## Notes
- This command does not touch Boomi or generate any component — selection + gate only.
