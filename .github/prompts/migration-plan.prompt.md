---
name: migration-plan
description: "Design the Boomi migration for the selected integrations using industry-standard defaults, list every consideration, then APPROVE PLAN or MODIFY PLAN"
agent: agent
argument-hint: "[integration names]"
---

# /migration-plan

## Goal
Turn each selected item's `IntegrationIR` (from `/analyze`, regardless of source platform)
into a human-readable migration blueprint — the direct input to `/migrate` — and get
explicit architect sign-off before any Boomi component is generated. Per-platform behaviour is
in `.github/sources/`.

**Don't ask questions.** Design decisions follow industry-standard Boomi practice
(`.github/boomi-production-standards.md`, §8 "Standard defaults"). Every decision taken on the
architect's behalf is listed as a numbered **consideration** in the plan. The architect reviews
the list and changes anything with **`MODIFY PLAN`** instead of answering questions one by one.
Missing *logic* is still never invented. A detail of a well-known application was looked up in
official documentation during `/analyze`. What is still unknown is built as a named, tracked
**placeholder process** with a note, and the rest of the integration is built (C22). An
integration is "Not built" only when most of its logic is unknown (above C22, default 50%) or
there is nothing to put a placeholder in. `MODIFY PLAN` supplies the information whenever the
architect has it.

## Source guide (load first)
Take the session's `source_type` (set by `/source-connect`; also the `source_type` in `.migration-staging/_inventory/session.json`, also the first line of `.migration-staging/_inventory/repo-inventory.md`), then load
**`.github/sources/<source_type>.md`** (`iib`, `webmethods`, `celigo`, `tibco`, `tdd` or `microservice`) before doing
anything else. It holds that platform's artifact model, construct→Boomi tables, scoring,
redesign guidance and placeholder rules. Never apply another platform's guide.

## Design standard (load second)
Load **`.github/boomi-production-standards.md`**. Every blueprint is designed to it: a senior
Boomi developer's modular, production-grade design, not a mechanical translation.

## Steps

1. Read `.migration-staging/_inventory/selected-flows.md`, `MigrationPlan/readiness.json` and
   `MigrationPlan/gap-report.md` (written by `/analyze`).

1a. **Apply the standard defaults (no questions).** Run, in this order:
   ```
   python scripts/build_readiness.py apply-defaults --flow-name <plan-key>
   python scripts/handler_config.py auto --flow-name <plan-key>
   python scripts/plan_considerations.py build --flow-name <plan-key>
   ```
   - `apply-defaults` gives every REVIEW item its standard handling and accepts it, and applies
     project-wide gaps to all integrations. Missing logic follows C22: placeholder processes,
     or a blocked integration when most of it is unknown. Nothing is asked.
   - If `build_readiness.py lookups` still lists a gap (a well-known application not yet
     looked up), do the lookup now exactly as `/analyze` describes, before designing.
   - `handler_config.py auto` uses the project's error / audit handlers when `.env` configures
     them and they verify in Boomi, otherwise placeholder Notify slots, and says why. It writes
     `handlers.json`. Don't ask whether the project has handlers.
   - `plan_considerations.py build` writes `considerations.md` / `.json`: the output-folder
     prefix (C01), handlers (C03, C04), the standard design decisions per trigger type
     (C02, C05-C19), unknown values (C21), review items with their handling, and the
     not-built gaps with what each needs.
   Design facts the source doesn't state (volumes, idempotency key, ordering, timeouts, failure
   behaviour) take the defaults in the considerations. Where the source *does* state them, the
   source wins: say so in that integration's blueprint.

2. **Redesign from the Boomi perspective, where it helps.** The plan is NOT a one-for-one
   copy of the source. Analyze the source structure first, then design the best native Boomi
   solution; state every redesign (what changed and why) in the blueprint so the architect
   can accept it with `APPROVE PLAN` or change it with `MODIFY PLAN`. Business behavior is preserved; source
   structure is not sacred. Source-specific redesign guidance is in the source guide.
   - **webMethods:** read the IR `consolidation` block
     (`python scripts/webmethods_parser.py <pkg> --json`) as the *proposed* grouping:
     **one Boomi process per integration entry point** (all single-use callee flows folded
     in, however many) plus **common subprocesses** for flows shared by 2+ integrations,
     called from the main processes and declared as shared dependencies. Show the
     architect a consolidation table (Integration | Folded flows | Common subprocesses) and
     a Common-subprocess table (Subprocess | Used by). Adjust the grouping if a better
     Boomi design exists, and say so. If entry points look wrong, re-run with `--entry`.
     `<pkg>` is the project folder: all packages are one call graph. Services listed in
     `consolidation.handler_candidates` (the project's common error / audit framework) are
     not rebuilt as `Common_` subprocesses: calls to them go to the handler slots (C03 / C04,
     Process Route, or the `[PLACEHOLDER]` slot). `consolidation.schedules` gives the run
     schedule of scheduled integrations for `/deploy`; `schedule_registrars` are not built.
     **Design from the real flow, shape by shape:**
     - Take each integration's `--outline` tree, with its inlined callees expanded in place,
       and translate it.
     - SEQUENCE exit-on DONE try/catch → Try/Catch. BRANCH → Decision / Route with every case
       and `$default`. LOOP → document flow. REPEAT → connector-level retry. EXIT FAILURE →
       Exception with the source message.
     - Adapter services become connector operations, Java services become Groovy (REVIEW),
       and WmPublic built-ins use their native equivalent.
     - Build the Maps from the IR's field mappings: MAPCOPY → map line, MAPSET → default /
       constant, transformer → map function, the same map. Group them **one Map per input
       message**.
     - Profiles come from the document types and service signatures.
     - Disabled source steps are dropped with a reason. pipeline-housekeeping built-ins
       (savePipeline / clearPipeline) are dropped too.
   - **IIB / Celigo / TIBCO / TDD: design from the source picture, shape by shape.** Start from
     the parser's outline (`--outline`: IIB flow outlines, Celigo flow outlines, TIBCO process
     outlines, TDD process-flow steps) and the IR's field mappings. Every source node / step /
     activity, and every mapping line, must end up in the blueprint as a Boomi shape or map
     line, or be explicitly merged / dropped with a reason. That is what the coverage check
     verifies.
     - **IIB:** ESQL SETs become Map lines (one Map per input message). The IF / Filter
       conditions and PROPAGATE / RouteToLabel targets become Decision / Route. THROW becomes an
       Exception with the source message, Environment state becomes DPPs / document cache, and
       catch / failure terminals become Try/Catch.
     - **Celigo:** a page generator becomes the source connector operation. Lookups become
       connector calls inside the Map, or a Cross Reference for static lookups. Routers become
       Route / Decision with the branch filters. Delta becomes `lastsuccessful` date parameters.
       `proceedOnFailure` becomes a per-document Try/Catch path.
     - **TIBCO:** mapper bindings become Map lines. Transitions (XPath / otherwise / error)
       become Decision / Route / Try/Catch, and activity config becomes connector operations.
   - **Microservice:** one `MAIN_<Handler>` per endpoint / job / listener (the IR
     `integrations`).
     - **APIs:** a thin `LISTENER_` per endpoint, and the controller's endpoints grouped into
       one API Service Component (`api_service_groups`). Use WSS for internal service-to-service
       calls and API management for external-facing APIs (see the source guide).
     - **Translation:** use the source guide's construct table. Reached service methods are
       folded in. Common_ candidates are only REVIEW proposals, so decide each one.
     - **Contracts and maps:** DTO fields become the profiles, and the IR mappings (MapStruct,
       AutoMapper, setters) become the map lines.
     - **Errors:** the error-to-status mapping becomes the listener's error responses.
     - **Placeholders:** config keys become connection placeholders / environment extensions.
     - **RED integrations** (WebSocket / SSE, ML, session state) are BLOCKED until a redesign
       is agreed.
   - **Blocked integrations are not designed.** List them in a "Not built — gaps" section
     with their gap ids, their unknown-logic share and what is needed. Never plan a skeleton, a
     dummy process or a stub subprocess of your own. For every gap built as a placeholder process
     (automatic or requested), design the integration fully and put a Process Call to its
     `PLACEHOLDER_<Subject>_<G-id>` process (named in
     `readiness.json` → `placeholder_processes`) at the missing step's position. In the
     coverage matrix the source items it stands in for get disposition `stand-in` with that
     process as `boomi_component` and the gap id as reason. Connection properties, credentials and environment values
     are planned as `<PLACEHOLDER_*>` values, tracked via `placeholder_registry.py`.

3. **Design to the production standard** (`.github/boomi-production-standards.md`):
   `LISTENER_` (API/listener triggers only) → `MAIN_` → `Common_`, Try/Catch on every process,
   connector-level retries, Decision + Exception for business rules, idempotency, volume and
   paging design, process options, and the AUDIT START / END / ERROR + ERROR HANDLER slots
   from the frozen `handlers.json`. State each design decision and why.

4. **One mapping per input message.** Where the source applies several transformations,
   some via external calls (lookups, services, functions), plan a **single Boomi Map** per
   input message, with the external calls made inside the map (map functions/connector
   lookups per field) instead of a chain of separate steps/maps. Check feasibility; if a
   single map isn't possible (e.g. a call changes the document structure), keep separate
   maps and state why in the blueprint.

5. **Main process + coverage matrix.** Design each integration as ONE process named
   `MAIN_<IntegrationName>` containing all its logic and mappings; only functionality shared
   across integrations becomes a `Common_<name>` subprocess. Then open
   `MigrationPlan/coverage.json` (created by `/analyze`; re-run
   `coverage_verifier.py init --flow-name <name>` if absent — it preserves entries already
   filled) and, for EVERY source item, set `disposition` (mapped / merged / native /
   placeholder [connection items only] / blocked [items of a BLOCKED integration — reason =
   gap id] / dropped), `boomi_component` and `boomi_shape`, plus a `reason` for anything not a
   straight 1:1 mapping. List the planned (buildable) components in `components` and the main
   process(es) in `main_processes`.
   Run `python scripts/coverage_verifier.py check --flow-name <name>`. If it reports
   missed/unmapped/unexplained items, fix the design or matrix and re-run — do not present
   the plan until it PASSES. Include the matrix as a "Source Coverage" table in the blueprint.

6. For each selected item, produce a blueprint containing:
   - **Overview** — purpose (inferred from naming/trigger), input/output shape, source
     platform.
   - **Component-by-component mapping** — each IR step → proposed Boomi shape/component,
     per the conversion tables in `copilot-instructions.md` for the relevant source
     platform, in execution order.
   - **Transformation logic translation** — each IR mapping/step rewritten as pseudocode for
     its target Boomi construct (Map function, Decision condition, Groovy snippet, etc.).
   - **Connector selection** — for every outbound REST/HTTP call, apply the HTTP Client vs
     REST Client preference rule from `copilot-instructions.md` ("Boomi Connector
     Selection") and state which was chosen and why.
   - **Custom-logic translation** — for JavaCompute/Java services/JavaScript hooks
     classified as pure mapping, the field-mapping table; for algorithm-class logic, target
     pseudocode; for anything requiring external I/O or manual review, an explicit "requires
     architect authoring" callout — never silently generated.
   - **Profile/contract translation** — proposed Boomi Profile structure for every IR data
     contract.
   - **Build readiness** — BUILDABLE / REVIEW (accepted?) / BLOCKED, with gap ids; blocked
     integrations are listed with what is needed, not designed.
   - **Process structure** — the `LISTENER_` / `MAIN_` / `Common_` layout per the production
     standard, shape by shape, with every path's end (Stop continue / Return Documents /
     Exception).
   - **Error handling plan** — process-wide Try/Catch, connector-level retries (counts),
     business-rule exceptions, catch-path behaviour (fail the execution vs return an error to
     the listener), HTTP status mapping for APIs.
   - **Audit & error-handler plan** — the START / END / ERROR audit and ERROR HANDLER slots
     from `handlers.json`: Process Route id, route keys, property contract, or `[PLACEHOLDER]`
     Notify. Metadata only.
   - **Listener/API architecture plan** — for listener/API triggers: a thin `LISTENER_<Name>`
     calling `MAIN_<Name>` (Passthrough Start; Success / Error return paths).
   - **Non-functional design** — idempotency key, volumes / batching / paging, ordering,
     process options (`allowSimultaneous`, `updateRunDates`, `workload`).
   - **API process specifics** — if this item is an API process, plan for an API Service
     Component, the advance-section incoming headers to declare, and the RESTful resource
     path structure, per `copilot-instructions.md`'s "Boomi API Processes" section.
   - **Placeholder plan** — list every configuration value (Cross Reference, Process
     Property, connection parameter, URL/host/username/password/API key/token/file
     path/queue name, or other environment-specific value; values only, never logic) that the
     source doesn't provide an actual value for, and the placeholder kind (`scripts/placeholder_registry.py`'s
     `PLACEHOLDER_KINDS`) that will be used — never silently invented at generation time
     without appearing here first.
   - **Dependency declarations** — which other planned components this one will reference
     by componentId (feeds `/migrate`'s dependency resolution directly).
   - **Considerations** — the rows of `considerations.md` that apply to this integration
     (its effective decisions, including any `MODIFY PLAN` changes). There is no "open
     questions" section: what isn't known is either a default listed here or a not-built gap.

7. **Present the plan in this order**, compactly:
   1. a summary table: integration | trigger type | status (BUILD / BUILD WITH PLACEHOLDER /
      NOT BUILT) | components;
   2. the **Considerations** (the content of `considerations.md`), so the architect sees every
      default in one place;
   3. "Built with a placeholder process" (what each stands in for, the note, `fail` or
      `passthrough`), the documentation lookups (found, with sources; not found), and "Not
      built", if any, with each integration's unknown-logic share;
   4. the blueprints (or a link to each `blueprint-<MAIN_x>.md` when there are many).
   End with the options:
   ```
   APPROVE PLAN                       build everything marked BUILD
   MODIFY PLAN: <id> <change>; ...     change considerations (several in one message)
   MODIFY PLAN: <G-id> <information>   supply the logic: replaces a placeholder process, or unblocks
   MODIFY PLAN: <G-id> block           don't build a placeholder for this gap: keep its integration blocked
   MODIFY PLAN: <G-id> placeholder passthrough    a placeholder that passes documents through instead of failing
   MODIFY PLAN: C22 <percent>          block integrations above this share of unknown logic (now 50%)
   MODIFY PLAN: all blockers placeholder          build the not-built integrations too, around placeholders
   ```
   Show the placeholder / block lines only when there are placeholder processes or not-built gaps.

8. **Handle `MODIFY PLAN`** (repeat as often as the architect wants; never re-ask the rest):
   - Each `C..` change: `python scripts/plan_considerations.py set --flow-name <key> --id C09 --value "<change>" [--integration MAIN_x]`
     ("for MAIN_x" in the message limits it to that integration).
   - `C01` (folder prefix): the same command with a short name or `standalone`.
   - `C03` / `C04` (handlers): write the Process Route ID, route key(s) and `HANDLER_PROPERTY_MAP`
     the architect gave into `.env` (IDs and keys only — never credentials), then
     `handler_config.py auto` and `plan_considerations.py build`.
   - A gap id with information: `plan_considerations.py set --id G1a2b3c --value "<information>"`.
     A blocker resolved this way makes that integration buildable; design it now. If the gap
     had a placeholder process, the information replaces it: drop the placeholder from the
     blueprint and design the real step.
   - **"G1a2b3c block"**: `plan_considerations.py set --id G1a2b3c --value block`. No placeholder
     for that gap: its integration is not built; drop it from the blueprints.
   - **"C22 70%"**: `plan_considerations.py set --id C22 --value 70%`. Integrations may change
     between built and not built: redesign or drop their blueprints accordingly.
   - **"G1a2b3c placeholder"** (optionally `passthrough` or `fail`):
     `plan_considerations.py set --id G1a2b3c --value "placeholder [passthrough]"`.
     **"all blockers placeholder"**: `plan_considerations.py set --id BLOCKERS --value "placeholder [passthrough]"`.
     This forces placeholders on an integration that is blocked because most of its logic is
     unknown, or switches a placeholder's mode. The integration becomes buildable; design it now
     with the Process Call to the placeholder process (see step 2). Say in one line, per gap, what the placeholder does: `fail` (default)
     raises an error naming the gap, so each document reaching it fails through the standard
     error path; `passthrough` hands documents on unchanged, which is only for testing the rest
     of the flow. Also say that `/deploy` refuses PROD while a placeholder process remains.
     Gaps with no step to stand in for (missing source, unreachable flow) are refused by the
     script with the reason: relay it.
   - **"G1a2b3c reset"**: `plan_considerations.py reset --id G1a2b3c` (back to the C22 rule).
   - "G1a2b3c applies to MAIN_x": `plan_considerations.py scope --id G1a2b3c --integration MAIN_x`.
   - A free-text change that names no id ("use 5 retries for the nightly job", "don't build
     MAIN_X in this wave"): map it to the matching consideration or to the wave selection, say
     which, and apply it.
   - A change to the design itself (a different grouping, another connector, a different map
     split): update the blueprint and the coverage matrix, and re-run
     `coverage_verifier.py check` until it PASSES.
   Then show **only what changed** (the updated considerations rows and any blueprint sections
   affected) and the same three options. A `MODIFY PLAN` change that contradicts the
   production standard (e.g. logging payloads, no Try/Catch) is applied only after stating the
   consequence in one line; the quality gate's mandatory checks still apply.

8a. **`APPROVE PLAN`** must appear literally in the architect's message before proceeding.
   Partial approval ("APPROVE PLAN for MAIN_A, MAIN_B") is allowed — track per-item approval
   state.

9. Write approved blueprints to `.migration-staging/<plan-key>/MigrationPlan/blueprint-<MAIN_name>.md`, one
   per interface (copied into each interface's own folder at `/migrate` Step 0), using `templates/blueprint-template.md` as the structure.

10. Prompt: "Run `/migrate` to generate and push Boomi components for the approved
   blueprint(s)."

## Notes
- The only AtomSphere API call here is the read-only verification inside `handler_config.py
  auto`, which pulls the configured Process Route component(s). Blueprint generation is
  otherwise local.
- `APPROVE PLAN` approves building the BUILDABLE components (REVIEW items carry their standard
  handling), including those built around placeholder processes. Not-built ones stay listed
  until `MODIFY PLAN` supplies what they need (or forces placeholders) — now or in a later
  `/migration-plan`. `APPROVE PLAN` is not possible while a documentation lookup is pending.
- `/migrate` builds from the effective considerations
  (`plan_considerations.py effective --id <C..> --integration <MAIN_x>`), so a `MODIFY PLAN`
  change is always honoured.
- This is the one command in the pipeline that most benefits from architect attention: once
  `APPROVE PLAN` is given, `/migrate` proceeds automatically end-to-end per "Prefer
  automation" — get the plan right here rather than expecting to redirect mid-migration.
