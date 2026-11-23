---
name: migration-plan
description: "Generate the full migration blueprint for selected flows/services/integrations; requires APPROVE PLAN"
agent: agent
---

# /migration-plan

## Goal
Turn each selected item's `IntegrationIR` (from `/analyze`, regardless of source platform)
into a human-readable migration blueprint — the direct input to `/migrate` — and get
explicit architect sign-off before any Boomi component is generated. Renamed from the
original `/plan`; now source-agnostic, with per-platform behavior in `.github/sources/`.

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

1a. **Ask for everything that is missing, in one batch, before designing.** Use AskUserQuestion
   (several questions if needed, one round) and **never default or guess** an answer:
   - **Handlers.** Run `python scripts/handler_config.py status`. If `ERROR_HANDLER_MODE` /
     `AUDIT_HANDLER_MODE` is blank, ask: does the project have a common error handler and/or
     audit handler? If yes, ask for the Process Route component ID, the route key(s) and the
     properties the handler reads (the `HANDLER_PROPERTY_MAP` contract). If no, placeholder
     Notify slots are used. Ask the architect to update `.env`, or record the answers there
     yourself if they ask you to. Then run `handler_config.py verify --flow-name <name>`
     (Process Route) or `freeze` (placeholder only). Do not continue until `handlers.json` is
     written. If `verify` reports a missing route key or an unreadable component, ask again.
   - **Blockers.** For every BLOCKER in the gap report, ask for the specific missing information
     (the gap's text says what). Record each answer with
     `python scripts/build_readiness.py resolve --flow-name <name> --gap <id> --answer "<answer>"`.
     If the architect doesn't have it, the integration stays BLOCKED.
   - **REVIEW items.** Show them (custom code to translate, PDF-reconstructed text, ...) and ask
     the architect to accept each one (`build_readiness.py accept --integration <MAIN_x>`) or
     to supply corrections.
   - **Project-wide gaps.** Ask which integration(s) they apply to.
   - **Other design-relevant facts** the source doesn't state but production design needs,
     asked only when they matter for this integration: expected volumes / batch sizes,
     duplicate-message behaviour (idempotency key), ordering, SLA / timeout, whether a failure
     should fail the execution or continue. Never ask for values that are placeholders
     (connection properties, credentials, endpoints).

2. **Redesign from the Boomi perspective, where it helps.** The plan is NOT a one-for-one
   copy of the source. Analyze the source structure first, then design the best native Boomi
   solution; state every redesign (what changed and why) in the blueprint so the architect
   can accept or reject it at `APPROVE PLAN`. Business behavior is preserved; source
   structure is not sacred. Source-specific redesign guidance is in the source guide.
   - **webMethods:** read the IR `consolidation` block
     (`python scripts/webmethods_parser.py <pkg> --json`) as the *proposed* grouping:
     **one Boomi process per integration entry point** (all single-use callee flows folded
     in, however many) plus **common subprocesses** for flows shared by 2+ integrations,
     called from the main processes and declared as shared dependencies. Show the
     architect a consolidation table (Integration | Folded flows | Common subprocesses) and
     a Common-subprocess table (Subprocess | Used by). Adjust the grouping if a better
     Boomi design exists, and say so. If entry points look wrong, re-run with `--entry`.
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
     with their gap ids and what is needed. Never plan a skeleton, a dummy process or a stub
     subprocess for missing logic. Connection properties, credentials and environment values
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
   - **Open questions** — anything the parser/IR couldn't resolve confidently; per
     "Important Operating Principles", never guessed at.

7. Present all blueprints together, then ask the architect to review.

8. Require the architect's next message to contain the literal phrase **`APPROVE PLAN`**
   before proceeding. Partial approval (approve some, hold others) is allowed — track
   per-item approval state.

9. Write approved blueprints to `.migration-staging/<plan-key>/MigrationPlan/blueprint-<MAIN_name>.md`, one
   per interface (copied into each interface's own folder at `/migrate` Step 0), using `templates/blueprint-template.md` as the structure.

10. Prompt: "Run `/migrate` to generate and push Boomi components for the approved
   blueprint(s)."

## Notes
- The only AtomSphere API call here is the read-only `handler_config.py verify`, which pulls
  the configured Process Route component(s). Blueprint generation is otherwise local.
- `APPROVE PLAN` approves building the BUILDABLE and accepted components only. Blocked ones
  stay listed until their gaps are resolved; re-run `/migration-plan` for them later.
- This is the one command in the pipeline that most benefits from architect attention: once
  `APPROVE PLAN` is given, `/migrate` proceeds automatically end-to-end per "Prefer
  automation" — get the plan right here rather than expecting to redirect mid-migration.
