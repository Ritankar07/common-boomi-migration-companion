---
name: debug
description: "Fetch execution logs and diagnose a failed run"
agent: agent
argument-hint: "<flow-name> [--execution-id <id>]"
---

# /debug <flow-name> [--execution-id <id>]

## Goal
Pull AtomSphere execution records for a migrated process and diagnose the failure against
the known source-to-target mapping, so fixes are traceable back to a specific blueprint
decision — source-agnostic.

## Steps

1. Get the evidence from the Boomi Platform API (never the Boomi UI or Process Reporting):
   - no execution id given: `python scripts/boomi_platform.py executions --flow-name <f>
     --process <MAIN_x> --status ERROR --limit 5` and take the newest;
   - then `python scripts/boomi_platform.py logs --execution-id <id> --flow-name <f>`: the
     process log (ProcessLog), saved to `migration-output/<folder>/logs/`. A parent's log holds
     its subprocesses' output and errors; subprocesses have no execution record of their own.
   - For a listener, the execution comes from the same query; `api-test` reproduces a call.
   `scripts/boomi_logs.py` still returns the raw execution record if needed.
2. Locate the failing shape and cross-reference it against
   `migration-output/<folder>/MigrationPlan/blueprint-<MAIN_name>.md` to identify which source
   construct it originated from (IIB node/ESQL/JavaCompute; webMethods FLOW step/Java
   service; TIBCO activity/process; Celigo export/import/mapping/JS hook).
3. Apply the BOOMI_THINKING framework (`references/BOOMI_THINKING.md`):
   - **B**oundary — where exactly did it fail (shape, connector, profile)?
   - **O**riginal intent — what did the source construct do here?
   - **O**bserved vs expected payload — diff actual vs expected document shape.
   - **M**apping — was the field/function translation correct?
   - **I**nfra — connection, credential, or environment issue rather than logic? Check
     whether a `<PLACEHOLDER_...>` value (per `scripts/placeholder_registry.py`) is still in
     place where a real value is now required.
4. Propose a fix: mapping correction (re-invoke `/mapping`), shape logic fix, or a note that
   the original blueprint needs revisiting via `/migration-plan`.
5. Log the diagnosis and fix to `migration-output/<folder>/logs/debug-log.md`.

## Notes
- Never re-push or re-deploy automatically from this command — hand back to `/migrate`,
  `/mapping`, or `/push` for the actual fix.
- After a fix is deployed to STG, re-run the failing case with `boomi_platform.py execute` /
  `api-test` (as `/unittest --run` does) and confirm it in the log.
