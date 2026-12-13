---
name: migrate
description: "Identify components and dependencies, create and push them in resolved order, then automatically validate the migration"
agent: agent
argument-hint: "<name>"
---

# /migrate <name>

## Goal
Turn an approved blueprint (`.migration-staging/<plan-key>/MigrationPlan/blueprint-<MAIN_name>.md`) into
native Boomi components — generated locally, pushed in dependency order so every
cross-reference uses a **real Boomi componentId**, then automatically validated — with no
user interaction required beyond the plan approval already given in `/migration-plan`,
except where the system genuinely cannot proceed without more information (see "When this
command asks the architect something" below).

Needs `BOOMI_TARGET_FOLDER` (or a folder resolved via `scripts/boomi_folder.py`) and working
credentials — run `python scripts/boomi_env_check.py --test-auth` first if unsure.

## Source guide (load first)
Take the session's `source_type` (set by `/source-connect`; also the `source_type` in `.migration-staging/_inventory/session.json`, also the first line of `.migration-staging/_inventory/repo-inventory.md`), then load
**`.github/sources/<source_type>.md`** (`iib`, `webmethods`, `celigo`, `tibco`, `tdd` or `microservice`) before doing
anything else. It holds that platform's artifact model, construct→Boomi tables, scoring,
redesign guidance and placeholder rules. Never apply another platform's guide.

## Design standard (load second)
Load **`.github/boomi-production-standards.md`** and build to it. You are a senior Boomi
developer: modular, production-grade processes with full error handling and metadata
auditing, built from the approved blueprint, not a mechanical translation.

## Rules (read first)
- **The approved plan is final.** `/migrate` never sends the architect back to
  `/migration-plan` and never re-asks plan questions. Source-coverage issues are reported as
  warnings only.
- **Build what the plan approved.** Build the components that `MigrationPlan/readiness.json`
  lists as `buildable`, plus REVIEW components the architect accepted. **Never** generate a
  skeleton, a dummy process, a stub subprocess or a "NOT IMPLEMENTED"/"TODO" shape of your own,
  and nothing at all for a BLOCKED integration (most of its logic unknown). Blocked integrations
  are reported, with their gap ids, in the validation report.
- **Placeholder processes.** Missing logic in a buildable integration is listed in
  `readiness.json` → `placeholder_processes` (automatic under C22, or requested with
  `MODIFY PLAN`). Build exactly those, and only those, with the script (never by hand):
  `python scripts/placeholder_process.py build --flow-name <folder>` (it writes
  `processes/PLACEHOLDER_<Subject>_<G-id>.xml` into the folder that owns it and records it in
  `placeholders.json`). In the calling `MAIN_` / `Common_` process, put the Process Call at the
  missing step's position with
  `python scripts/placeholder_process.py call-shape --name <PLACEHOLDER_...> --shape <n> --x <x> --y <y> --to <next shape>`
  and list the placeholder in that process's `depends_on`. Quality-gate it with
  `--role placeholder` and register it with `metadata={"role": "placeholder"}`.
- **Unknown values only** (connection properties, credentials, endpoints, environment values)
  → `<PLACEHOLDER_*>` via `placeholder_registry.record(...)`.
- **Handlers:** read the frozen `MigrationPlan/handlers.json` (never `.env` directly). Build
  every AUDIT START / AUDIT END / AUDIT ERROR / ERROR HANDLER slot with
  `handler_config.render_handler_block(hc, slot, integration, start_n, x, y)`, each on its own
  Branch path. `[PLACEHOLDER]` slots are also recorded with
  `placeholder_registry.record(flow, <process>, "<slot>", "AUDIT_HANDLER"|"ERROR_HANDLER", "project has no common handler")`.
- **Considerations:** build to the plan's effective considerations
  (`MigrationPlan/considerations.json`; for one value
  `python scripts/plan_considerations.py effective --flow-name <plan-key> --id C09 --integration MAIN_x`).
  They hold the standard defaults plus every `MODIFY PLAN` change (retries, timeouts, error
  behaviour, idempotency, ordering, paging, process options, ...). Don't re-decide them.
- **Every process has Try/Catch error handling** per the standard (`MAIN_` audits + error
  handler on the catch path; `Common_` re-throws; `LISTENER_` returns a mapped error response).
- **Mappings:** one Map per input message; external calls for field transformations are made
  inside the map, as laid out in the plan.
- **Quality gate before push:** every process must PASS
  `python scripts/process_quality.py --flow-name <name> --file processes/<file>.xml --role main|common|listener`.
  If it fails, fix the XML and re-check (self-correction, within the approved design). Never push
  a failing process, and never "fix" a failure by removing error handling or audit slots.

## Steps

0. **Step 0: determine the interface names and create the output folders.** Before anything
   is generated:
   ```
   python scripts/output_layout.py step0 --plan-key <plan-key>
   ```
   - It creates one folder per approved, buildable interface,
     `migration-output/<ProjectShort>_<Interface>/` (`<Interface>` = the `MAIN_` name without
     `MAIN_`; no prefix for a standalone interface). It adds the project's shared folder
     `migration-output/<ProjectShort>_Shared/` when common subprocesses or shared
     connections/profiles exist.
   - Every folder gets `processes/ connections/ profiles/ maps/ properties/ MigrationPlan/
     TestCases/ Documentations/ logs/`.
   - The plan files and the interface's blueprint are copied in. `MigrationPlan/project.json`
     records the project, plan key, source commit and where shared dependencies live.
   - Nothing under `migration-output/` exists before this step, and blocked interfaces get
     no folder.

   Tell the architect which folders were created (no approval needed), then continue at once.
   From here on `--flow-name` is the **folder name** (e.g. `OrderMgmt_CustomerOrder`).

   **Where each component goes:**
   - The interface's `MAIN_` / `LISTENER_` process and its maps, profiles, connections and
     properties go in the interface folder.
   - `Common_` subprocesses and connections/profiles used by 2+ interfaces go in
     `<ProjectShort>_Shared/` and are pushed **first**:
     `dependency_resolver.py --flow-name <ProjectShort>_Shared`.
   - Interfaces reference shared components with `{{component:<name>}}`. The resolver finds
     their componentIds in the shared folder's registry.
   - Never put components of two interfaces in one folder.

1. Confirm the blueprint was approved (`APPROVE PLAN` in session, or an approval marker in
   the blueprint file). Pre-flight checks, all technical, no plan questions:
   - `MigrationPlan/handlers.json` exists (`handler_config.py show`). If it is missing, report
     that `/migration-plan` did not finish and stop.
   - `MigrationPlan/readiness.json` exists. Take the build list from `buildable` plus the
     accepted REVIEW components. Anything else is reported as not built.
   - `MigrationPlan/considerations.json` exists. If it is missing, run
     `plan_considerations.py build --flow-name <plan-key>` (it only records the defaults the
     plan applied) and continue.

2. **Identify all required components and dependencies** from the blueprint's
   "Dependency declarations" section: build the full component list (processes,
   connections, profiles, maps, properties/cross-references) with a `depends_on` list for
   each — this is exactly the input `scripts/dependency_resolver.py` needs.

   **webMethods:** the component list comes from the approved blueprint's consolidation
   plan — one process per integration entry point (its folded-in flows built into that
   single process, as redesigned in the plan) plus the common subprocesses. Common subprocesses are generated and pushed
   FIRST; each main process lists them in `depends_on` and calls them via
   `{{component:<Common_Subprocess>}}`. Build each common subprocess once, never per caller.
   Never generate a separate Boomi process for a folded-in flow.

   Each integration's process is named `MAIN_<IntegrationName>` and contains all of its logic
   and mappings; only `Common_*` subprocesses (and a thin `LISTENER_<Name>` for API/listener
   triggers) are separate. Use the names in `MigrationPlan/coverage.json` (`components`). Do
   not re-run the plan gate here.

3. **Generate each component's XML locally**, in the same dependency order the resolver
   will later push them in (leaves — connections, profiles, maps — before the processes
   that reference them):
   - Any reference to another planned component's componentId is written as the literal
     token `{{component:<dependency-name>}}` — never a guessed or fabricated ID. See
     `copilot-instructions.md`'s "Dependency Token Convention".
   - Any configuration value the source didn't provide (a cross reference, process
     property, connection parameter, URL, host, username, password, API key, token, file
     path, queue/topic name, or other environment-specific value) is filled via
     `scripts/placeholder_registry.py`'s `record(...)` — never hand-written inline — so it's
     tracked for the validation report automatically. Do not stop to ask the architect for
     each one; only ask if a value is genuinely required to create the component at all
     (e.g. a component type field with no valid default).
   - Every generated process follows `.github/boomi-production-standards.md`: execution
     context, AUDIT START, process-wide Try/Catch, connector-level retries, business logic,
     AUDIT END, and a catch path with AUDIT ERROR + ERROR HANDLER (`MAIN_`), a re-throw
     (`Common_`) or a mapped error response (`LISTENER_`). Handler slots come from
     `handler_config.render_handler_block()`. Every path ends explicitly, and no path is unwired.
   - Listener/API integrations: a thin `LISTENER_<Name>` calls `MAIN_<Name>` (Passthrough
     Start, Success / Error return paths) per "Listener Process Architecture".
   - Placeholder processes first (they are leaves): `placeholder_process.py build --flow-name <folder>`
     for each Step-0 folder (the shared folder holds those of a `Common_` or of several
     integrations), then the callers.
   - Register each process with its role:
     `register_generated(..., metadata={"role": "main"|"common"|"listener"|"placeholder", "is_listener": <bool>, "integration": "MAIN_<Name>"})`.
     The validator picks its checks from this.
   - Run `process_quality.py` on each process before registering it as ready to push.
   - Outbound REST/HTTP calls use the HTTP Client vs REST Client selection rule from
     `copilot-instructions.md`'s "Boomi Connector Selection".
   - API processes get an API Service Component with the advance-section incoming headers
     and RESTful resource paths per "Boomi API Processes".
   - Write each file to the correct subfolder per `boomi_common.COMPONENT_TYPE_SUBFOLDER`
     (`processes/`, `connections/`, `profiles/`, `maps/`, `properties/`), then register it:
     `component_registry.register_generated(flow_name, component_name, local_file,
     component_type=..., depends_on=[...])`.

4. Validate every generated component's shape/type names against `references/` before
   registering it as ready to push. Every process must also PASS `process_quality.py`.
   Anything that still fails after self-correction is left out of the push batch and reported,
   rather than pushing something that would fail platform validation or production review.

5. **Resolve dependencies and push, in one call:**
   ```
   python scripts/dependency_resolver.py --flow-name <ProjectShort>_Shared --folder <folder-id>   # first, if it exists
   python scripts/dependency_resolver.py --flow-name <ProjectShort>_<Interface> --folder <folder-id>
   ```
   This topologically sorts all pending components, and for each one in order: substitutes
   any `{{component:X}}` tokens with X's already-resolved componentId, pushes it (create or
   update, reusing an existing componentId from a prior run automatically), and only then
   moves on to components that depend on it. If it reports `blocked` components (a cycle or
   a reference to something not in this run's component list), stop and report — that's a
   blueprint problem to fix in `/migration-plan`, not something to guess past.

6. **Retrieve/verify existing components when referenced.** If a dependency is a component
   from a *previous* migration run (already pushed, componentId already in the registry),
   the resolver reuses that componentId directly — it does not re-push or duplicate it. If
   the blueprint references a component this run doesn't know about at all (e.g. a shared
   connection from another flow's output), pull it explicitly first:
   ```
   python scripts/boomi_pull.py --verify --component <known-id>
   ```
   and only proceed once its existence is confirmed.

7. **Continue until every planned component is created** — this command does not stop
   after one component to ask for confirmation; it drives the full dependency graph to
   completion (or to a reported blocked/failed state) in one pass.

8. **Automatically validate** — no separate command needed:
   ```
   python scripts/migration_validator.py --flow-name <folder>      # once per Step-0 folder
   ```
   Save each report to `migration-output/<folder>/logs/validation-report.md`.
   It checks component completeness, reference resolution and process structure
   (`process_quality.py`: Try/Catch, audit and handler slots, no skeletons, no unwired paths,
   no secrets). It lists blocked integrations ("Not Built") with their gap ids, has a
   report-only "Source Coverage" section, and folds in every placeholder recorded in step 3.

9. Print the validation report exactly as `migration_validator.render_report()` produces it,
   followed by `placeholder_registry.report_section()` if any placeholders were used.

10. Write the full generation + push + validation summary to
    `migration-output/<folder>/logs/generation-summary.md` (and the validation report to
    `logs/validation-report.md`), including
    `component_registry.summary_table(name)`.

11. Show a "what next?" menu:
    - If the report status is `PASSED WITH WARNINGS` or `FAILED`: point at the specific
      missing/broken/warned items, and suggest `/push` to retry anything not yet resolved.
    - If integrations were not built: list each with what the architect must supply (from the
      gap report), and say that `/migration-plan` with `MODIFY PLAN: <gap id> <information>`
      builds them (or `MODIFY PLAN: <gap id> placeholder` to build them now around a
      placeholder process).
    - If placeholder processes were built: list each with the gap it stands in for and say that
      `/deploy` refuses PROD until they are replaced.
    - If `PASSED` cleanly: `/document`, `/unittest`.

## When this command asks the architect something

Never for plan-level information: missing values are placeholders, and missing logic is a
placeholder process (or, when most of an integration is unknown, a reported blocked integration)
listed in the plan's considerations. The only exception is a technical
blocker that no placeholder can cover (Boomi credentials in `.env` are absent, or
`handlers.json` is missing). Report it and stop. Don't ask design questions and don't route
back to `/migration-plan`.

## Notes
- RED items are never generated as stubs. If the plan resolved their design they are built
  completely. Otherwise the gap is a placeholder process, or the integration is BLOCKED and
  reported when most of its logic is unknown.
- `/migrate` pushes automatically as part of this pipeline — that's what makes real
  componentIds available for cross-referencing. `/push` is for the separate, ad-hoc case
  (something failed here, or was hand-edited afterward via `/pull-component`/`/mapping`).
- Never deploys — deployment is `/deploy`, a separate, explicitly gated step.
