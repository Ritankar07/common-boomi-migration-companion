---
name: push
description: "Explicitly push components not yet in Boomi, or changed since their last push — always with a choice of scope"
agent: agent
argument-hint: "[flow-name] [component-name]"
---

# /push [flow-name] [component-name]

## Goal
`/migrate` already pushes components automatically as part of its pipeline. `/push` is for
the **ad-hoc, explicit case**: something wasn't successfully moved to Boomi (a `/migrate`
run failed partway, verification flagged a gap) or something changed locally since its last
push (e.g. after `/pull-component` + hand-edit, or after re-running `/mapping` on one
component). It never runs silently — it always presents the architect with a choice of
scope before pushing anything.

## Steps

1. Resolve `flow-name`:
   - If given as an argument, use it.
   - If not given, list interface folders under `migration-output/` (e.g. `OrderMgmt_CustomerOrder`, `OrderMgmt_Shared`) that have a component registry (`MigrationPlan/component-registry.json`) and
     ask which one.

2. Read the registry for that flow (`scripts/component_registry.py` ->
   `summary_table(flow_name)`, `pending_components`, `new_only`, `changed_only`) and present
   the current state:
   - **New** — generated locally, never pushed.
   - **Changed** — pushed before, but the local file has been regenerated/edited since.
   - **Pushed** — already in Boomi and unchanged since.
   - **Verify failed** — registry has a componentId but the last `/migrate` verification
     pass or a `/pull-component --verify` couldn't confirm it exists — treat like "changed"
     for push purposes.

3. If a `component-name` argument was given, skip straight to pushing just that one
   component (still confirm it's actually pending — if it's already `pushed` and unchanged,
   say so and ask if the architect wants to force a push anyway rather than doing it
   silently).

4. Otherwise, **always ask the architect to choose a scope** before pushing anything:
   - **Push all pending** — every `new` + `changed` (+ `verify_failed`) component.
   - **Push new only** — components never pushed before.
   - **Push changed only** — components pushed before but edited/regenerated since.
   - **Select specific component(s)** — architect names one or more from the table.
   - **Cancel** — do nothing (always a valid choice; don't push by default just because the
     command was invoked).

5. Resolve the target folder (`BOOMI_TARGET_FOLDER`, or ask/resolve via
   `scripts/boomi_folder.py` if this flow uses a different folder than the default).

6. Run the dependency-aware push for the chosen scope — this goes through
   `scripts/dependency_resolver.py`, not raw `boomi_push.py`, so any `{{component:X}}`
   token in a selected component's XML is substituted with X's real componentId first (if
   X is already resolved) rather than being pushed literally:
   ```
   python scripts/dependency_resolver.py --flow-name <flow-name> --folder <folder-id>
   ```
   for "push all pending" (its default is every pending component, in dependency order).
   For "new only" / "changed only" / a specific component, pass the relevant name(s)
   explicitly:
   ```
   python scripts/dependency_resolver.py --flow-name <flow-name> --folder <folder-id> --component <name> [--component <name> ...]
   ```
   using `component_registry.new_only(flow_name)` / `changed_only(flow_name)` to build that
   list for the "new only"/"changed only" choices. Each successful push updates the registry
   with the returned componentId automatically.

7. Report per-component results (pushed / failed, with the componentId or error). For any
   failure, leave that component's registry status as `changed`/`new` (not `pushed`) so it's
   correctly picked up again next time.

8. If everything requested pushed successfully, offer to run
   `python scripts/migration_validator.py --flow-name <flow-name>` to confirm (this both
   verifies existence and re-checks reference/process structure), and suggest `/deploy` if
   this was the last outstanding component for the flow.

## Notes
- `/push` never guesses scope — if invoked bare with no component name, it always shows the
  choice menu in step 4 rather than assuming "push everything."
- Never embed `BOOMI_API_TOKEN` in logs or in the component XML itself.
