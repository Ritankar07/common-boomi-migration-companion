# Full Workflow Guide — Common Boomi Migration Companion

This guide walks through one migration wave end to end, for any source. It covers what each
command does, what it writes and what you are asked. The example uses a webMethods package
belonging to an "Order Management" project. Commands for the other sources are noted where
they differ.

Before you start, complete [`SETUP-AND-EXECUTION.md`](SETUP-AND-EXECUTION.md). The short
version: open the workspace in VS Code, switch Copilot Chat to **Agent** mode, and run
`/setup-environment` until it reports READY with the Boomi connection test passing. Run every
command below in Agent mode.

---

## 1. Connect the source

You have two options.

**Option A: copy the files in, then `/source-connect`.**

```
mkdir webmethods-source\OrderPkg          (then copy the complete package in)
/source-connect
```

**Option B: clone from Git with `/repo-connect`.** This is typical for microservices, but works
for any source:

```
/repo-connect https://github.com/acme/order-service
```

- **The clone:** it is shallow and git-ignored, so the companion never commits another repo.
  Origin, branch and **commit SHA** are recorded in `repo-source.json`.
- **Authentication:** use your git credential helper, SSH key or `gh auth login`. A URL that
  contains credentials is refused.
- **Under the hood:** `python scripts/repo_connect.py --repo <url> [--branch b] [--source-type microservice] [--subdir path]`.
  Refresh later with `--refresh --name <folder>`.

**Both options then:**
- show the source menu:
  1. IBM IIB
  2. webMethods
  3. Celigo
  4. TIBCO
  5. TDD
  6. Java / .NET / Python microservice
- take the platform from the folder when it's unambiguous (the menu appears only when it isn't);
- default the project to the source subfolder and its short name
  (`output_layout.py suggest-short`, e.g. `OrderMgmt`) as the output-folder prefix, without
  asking. It shows up as consideration C01 in the plan; `MODIFY PLAN: C01 <Short>` or
  `MODIFY PLAN: C01 standalone` changes it;
- classify every file and write `.migration-staging/_inventory/repo-inventory.md` and `session.json`.

Each source folder's `README.md` describes the file layout it expects. Export **complete**
packages / projects / applications. Cross-references are needed for a correct migration.

## 2. Analyze

```
/analyze
```

Copilot runs the source's parser, saves the IR, and builds the gap report.

| Source | Parser |
|---|---|
| IIB | `python scripts/iib_ir_adapter.py iib-source/OrderApp --outline` |
| webMethods | `python scripts/webmethods_parser.py webmethods-source/OrderPkg --outline` |
| Celigo | `python scripts/celigo_parser.py celigo-source/OrderSync --outline` |
| TIBCO | `python scripts/tibco_parser.py tibco-source/OrderProject --outline` |
| Microservice | `python scripts/microservice_parser.py microservice-source/order-service --outline` |
| TDD | `python scripts/tdd_parser.py tdd-source/OrderPlatform` |

What you get:

- **An integration table.** One row per integration (a `MAIN_` process, not one per source
  file), with GREEN / AMBER / RED and the reason. Microservice endpoints are numbered across the
  repo.
- **The consolidation.**
  - Each integration is an entry point: a flow with an input node or trigger, a process with a
    starter, a flow with a schedule or webhook, or an endpoint / job / listener.
  - Callees used by only one integration are folded into it.
  - Logic shared by 2+ integrations becomes a `Common_` subprocess.
- **The outline.** A readable step tree per flow, in execution order, with branch, loop, retry
  and error paths. This is the source picture that the design starts from.
- **Field-level mappings** taken from the source (ESQL `SET`, webMethods `MAPCOPY` / `MAPSET` /
  transformers, Celigo mapping fields / lists / v2, TIBCO input bindings, MapStruct / AutoMapper
  / setters, TDD tables / Excel sheets).
- **The gap report** (`.migration-staging/<plan-key>/MigrationPlan/gap-report.md`), produced by
  `coverage_verifier.py gaps`:
  - **LOOKUP:** about a well-known application (Salesforce, SAP, ServiceNow, ...). Copilot
    looks it up before it can count as missing: first the local Boomi references, then the
    vendor's and Boomi's official documentation on the web (never blogs or forums). Found, it is
    resolved and the source is recorded in the gap report; not found, it is missing logic.
  - **Missing logic:** built as a placeholder process (`PLACEHOLDER_<Subject>_<gap id>`) where
    the logic belongs, with a note, and the rest of the integration is built. It raises an error
    naming the gap until you replace it. `/deploy` refuses PROD while one remains;
  - **BLOCKER:** most of the integration's logic is unknown (above C22, default 50% of its
    steps), or there's nothing to put a placeholder in, so the integration won't be built;
  - **PLACEHOLDER:** a connection or environment value;
  - **REVIEW:** needs your acceptance;
  - each integration is BUILDABLE / REVIEW / LOOKUP / BLOCKED, with its unknown-logic share.

  In `/migration-plan` you can change this per gap: `MODIFY PLAN: <gap id> block` builds no
  placeholder for it, `MODIFY PLAN: <gap id> placeholder passthrough` passes documents through
  instead of failing, `MODIFY PLAN: C22 70%` moves the threshold, and
  `MODIFY PLAN: all blockers placeholder` builds even the mostly-unknown integrations.

Copilot also reads the source itself and adds anything the static parser missed. It says so
openly and never quietly reclassifies a gap.

## 2a. Document the source as-is (optional)

```
/as-is-doc
```

This documents the legacy source as it runs today, not the Boomi design. It writes:
- `as-is-overview.md`: the integrations, a landscape diagram of systems, shared logic,
  connections and complexity;
- one `as-is-<MAIN_x>.md` per integration: the trigger, a simple flow diagram, the steps in
  order, ingress and egress with protocols, downstream application calls, and error handling.

Copilot then asks once whether you want **draw.io** diagrams. These cover the complete data
flows, orchestration logic, ingress/egress and downstream application calls (one file per
integration with a page for each), plus a landscape of all integrations. Answer with the views
or integrations you want, or "no". The files open in VS Code with the recommended Draw.io
Integration extension and are fully editable.

Everything goes to `.migration-staging/<plan-key>/AsIs/`. `/migrate` Step 0 copies each
interface's files into its `Documentations/as-is/`.

## 2b. Check feasibility in Boomi (recommended)

```
/feasibility-study                  (the selection, or all integrations)
/feasibility-study MAIN_CreateOrder
```

Every source step and connection is checked against the official Boomi reference material in
`references/` (synced from `OfficialBoomi/bc-integration`). The report cites the reference file
behind each "Boomi can do this". It combines that with the analysis: complexity, blockers,
review items and RED patterns.

Each integration gets one verdict:
- **FEASIBLE**;
- **FEASIBLE WITH CONDITIONS** (review items, a connector to confirm, AMBER complexity);
- **FEASIBLE AFTER REDESIGN** (e.g. checkpoint or XA transactions);
- **BLOCKED - INFORMATION NEEDED**;
- **NOT FEASIBLE IN BOOMI AS-IS** (streaming sockets, ML inference, session state, OS calls).

Copilot then reviews what the script couldn't confirm: it reads the cited references and the
custom code, checks unconfirmed connectors with `/marketplace`, and looks at volumes and
non-functional needs. It adds an **Expert review** with the final verdict, redesign proposals
and an indicative effort size (S / M / L / XL). The report is
`MigrationPlan/feasibility-report.md`.

## 3. Select the wave

```
/select-flows
```

Copilot proposes the wave: every integration that isn't BLOCKED or RED. Type **`YES MIGRATE`**
to accept it, or `YES MIGRATE` with your own selection by name, number, range (`1-4`),
controller / service, or score (`ALL GREEN`, `GREEN AND AMBER`, `ALL except RED`). AMBER and RED
items have their risks restated.

## 4. Plan

```
/migration-plan
```

1. **Standard defaults, no questions.** Copilot runs:
   - `build_readiness.py apply-defaults`: every REVIEW item gets the standard handling for its
     category; project-wide gaps apply to all integrations; missing logic becomes placeholder
     processes, or blocks an integration that is mostly unknown (C22);
   - `handler_config.py auto`: the project's handlers when `.env` configures them and they verify
     in Boomi, otherwise `[PLACEHOLDER]` Notify slots (with the reason);
   - `plan_considerations.py build`: the numbered **considerations** list (`considerations.md`).
     It covers the output prefix, handlers, error behaviour per trigger type, retries, timeouts,
     idempotency, ordering, paging, delta state, process options, logging, connectors, naming,
     unknown values, review items, and the not-built gaps with what each needs. The full table
     of defaults is §8 of the production standards.
2. **The design.** It is produced from Boomi's perspective and follows
   [`.github/boomi-production-standards.md`](.github/boomi-production-standards.md):
   - a thin `LISTENER_` for API / listener triggers;
   - one `MAIN_` holding all the logic, with the AUDIT START / END / ERROR and ERROR HANDLER
     slots;
   - `Common_` subprocesses for shared logic;
   - connector-level retries, Decision + Exception for business rules, one Map per input
     message, idempotency and paging;
   - every redesign stated with its reason.
3. **The coverage check.** Every source step, mapping, connection and contract is mapped to a
   Boomi component or explicitly merged / dropped / blocked with a reason.
   `python scripts/coverage_verifier.py check --flow-name <plan-key>` must **PASS** before the
   plan is shown.
4. **The blueprints.** One per interface (`blueprint-<MAIN_x>.md` in staging) with:
   - readiness;
   - process structure;
   - error, audit and handler plan;
   - non-functional design;
   - the shape-by-shape mapping;
   - the source coverage table;
   - the placeholder plan.

The plan opens with a summary, then the considerations, then anything not built, then the
blueprints. Review the considerations and change what you need in one message, for example:

```
MODIFY PLAN: C10 read timeout 60 s for MAIN_CreateOrder; C01 OrderMgmt
MODIFY PLAN: G64706d Match ERP orders to CRM accounts by customerNo; skip CANCELLED orders
```

Copilot applies the changes (`plan_considerations.py set` / `scope`), redesigns what they
affect, re-runs the coverage check and shows only what changed. Repeat as often as you like.

For handlers, give the Process Route ID, route key(s) and property map in the `MODIFY PLAN`
message (`C03` / `C04`). Copilot writes them to `.env` and re-runs `handler_config.py auto`.

Type **`APPROVE PLAN`** to build everything marked BUILD. Not-built integrations stay listed
until a `MODIFY PLAN` supplies what they need.

## 5. Migrate

```
/migrate
```

`/migrate` runs to completion without stopping to ask:

0. **Step 0: output folders.** `python scripts/output_layout.py step0 --plan-key OrderMgmt`
   creates `migration-output/OrderMgmt_CreateOrder/`, `OrderMgmt_ShipOrder/` and so on, plus
   `OrderMgmt_Shared/` when there are shared components. Each folder gets `processes/`,
   `connections/`, `profiles/`, `maps/`, `properties/`, `MigrationPlan/`, `TestCases/`,
   `Documentations/` and `logs/`. Nothing existed under `migration-output/` before this step.
1. **Generate** each component locally, in dependency order:
   - references to other components are `{{component:<name>}}` tokens, never guessed IDs;
   - connection / environment values come from `placeholder_registry.record(...)`;
   - handler slots come from `handler_config.render_handler_block(...)`.
2. **Quality gate:** `process_quality.py` checks every process (Try/Catch, audit and handler
   slots, wired paths, valid Stops and Process Route references, no skeleton / TODO content, no
   secrets). A failing process is fixed within the approved design or left out and reported.
   It is never pushed.
3. **Push** with `dependency_resolver.py`, the shared folder first and then each interface.
   Real componentIds are substituted into dependents just before they are pushed, including
   across folders.
4. **Validate** with `migration_validator.py` for each folder. The report is saved to
   `logs/validation-report.md` and covers:
   - components;
   - references;
   - process checks;
   - placeholders;
   - not-built (blocked) integrations;
   - a report-only source-coverage section.

```
Migration Validation
====================
Status: PASSED WITH WARNINGS
Components:   Created 6 · Expected 6 · Missing 0
References:   Valid 9 · Broken 0
Not Built:    Blocked 1 (MAIN_Stream — gap Gxxxxxx)
Processes:    Valid 3 · Warnings 1 · Errors 0
Warnings:
  - MAIN_CreateOrder: AUDIT START is a placeholder Notify — replace with the common audit handler when available
  - CONN_ERP password uses placeholder value
Overall Status: PASSED WITH WARNINGS
```

## 6. Re-push (only if needed)

```
/push OrderMgmt_CreateOrder
```

A menu offers: all pending / new only / changed only / one component / cancel. It uses the same
dependency resolver and quality gate.

## 7. Deploy

```
/deploy OrderMgmt_CreateOrder --env stg
```

STG comes first. PROD requires a confirmed STG run in the same session.

- **Handler check:** the common handler Process Route and its subprocesses must already be
  deployed in the target environment, checked with the DeployedPackage query
  (`boomi_platform.py deployments`). Process Route participants are not bundled with the
  parent, and the companion never deploys them on the project's behalf.
- **Placeholder check:** remaining placeholder credentials or handler slots give a warning
  before STG and block PROD unless you confirm.
- **Status:** deployment status is polled and confirmed by the DeployedPackage query, not
  assumed and not checked in the UI.
- **Environment extensions:** `extensions template` writes
  `properties/extension-values.<env>.json` from the placeholders. You type the non-secret
  values there and put secrets in `.env` under the key names it lists. `extensions apply` shows
  a dry run, then sends them with `--apply` (PROD also needs `--confirm-prod`).
- **Schedules:** schedule-triggered integrations get their run schedule from the source timer
  through the ProcessSchedules API (`schedule set`, dry run first).

## 7a. Put APIs under API management (API integrations)

```
/boomi-apim OrderMgmt_CreateOrder
```

For a deployed API interface, Copilot first checks which API management product your
credentials reach (`python scripts/apim.py check`). It picks the Boomi API Gateway when
available, otherwise API Control Plane, otherwise Cloud API Management. Then it shows an
**APIM plan** with defaults:

| Id | Default |
|---|---|
| A01 | Platform: Boomi API Gateway |
| A02 | API keys plus the gateway's Authentication Source (JWT preferred) |
| A03 | Plan `<Prefix>-Standard`: 600 calls per minute, 1,000,000 per month, 10 MB messages |
| A04 | STG first, PROD on request |
| A05 | No consumers or keys unless you name one |
| A06 | Edge policies to set in the gateway UI (size limit, threat protection, CORS, IP filtering) |
| A07 | Generated OpenAPI 3 (`Documentations/openapi.json`) |
| A08 | Published endpoint recorded after deployment |
| A09 | API Control Plane product, or Cloud API Management package |

Change rows with `MODIFY APIM: A03 1200 per minute, 500,000 per month` and approve with
**`APPROVE APIM`**. Copilot shows a dry run, then applies it to STG:
- the Authentication Source is chosen;
- the plan is created or reused and attached to the API's deployment;
- the published endpoint is looked up;
- with a named consumer, an application and a key are created (the key is shown masked).

Everything is logged to `logs/apim-log.md`. Policies, keyless plans, the Developer Portal and
creating an Authentication Source are UI-only in Boomi; they're listed as a checklist, not
scripted. PROD repeats the same steps when you ask.

## 8. Test and document

```
/unittest OrderMgmt_CreateOrder
/document OrderMgmt_CreateOrder --confluence
```

`/unittest` produces:
- test cases from every logic branch in the source;
- AUDIT START / END / ERROR and ERROR HANDLER assertions;
- one negative test per Try/Catch;
- how each case runs: `execute` for scheduled / batch processes, `api-test` for listeners.

`/unittest <flow> --run` then runs them on STG through the Boomi Platform API: it checks the
deployment, executes the process or calls the endpoint, waits for the execution record,
downloads the process log and checks AUDIT START / END (or ERROR). Results go to
`TestCases/test-results.md`; nobody opens Test mode or Process Reporting.

For API integrations it also writes `api.json`, plus positive / negative / edge test data, and
builds a Postman v2.1 collection (optional; `api-test` runs the same data without Postman):
`python scripts/export_postman.py --folder migration-output/<folder>/TestCases/<Interface>_API_<Verb>_<Resource>/`.

`/document` writes the as-built TDD, mapping spec and migration report to `Documentations/`,
and optionally to Confluence.

## If something breaks

```
/debug OrderMgmt_CreateOrder --execution-id <id>
```

`/debug` gets the execution record and the process log through the Platform API
(`boomi_platform.py executions` and `logs`, no Process Reporting) and maps the failing shape back to its source construct
through the blueprint. It applies the BOOMI_THINKING framework and logs the diagnosis to
`logs/debug-log.md`.

If a **script** fails, Copilot may fix the script itself, never credentials, gates, scoring or
validation rules. It logs the fix to `.activity-log/script-fixes.md` and retries. After one
failed fix attempt it stops and reports.

---

## Source-specific tips

**IIB / ACE**
- Point the adapter at the whole application, not a single flow. Subflows used by several flows
  become `Common_` subprocesses.
- ESQL `SET` statements become Map lines. IF / Filter / RouteToLabel become Decision / Route,
  and THROW becomes an Exception.
- A Compute node whose ESQL module is missing becomes a placeholder process, so include all `.esql` files.
- JavaCompute with external I/O is REVIEW: the Java code is ported as connector operations plus
  Groovy.

**webMethods**
- Put the whole project in one subfolder: the integration packages **and** the common / utility
  / framework packages they call (an IS `packages` folder, a repository or package ZIPs all
  work). All packages are read as one call graph; shared framework flows become `Common_`
  subprocesses, and error / audit handler services are mapped to the handler slots.
- One `MAIN_` per entry service. Single-use callee flows are folded in, so 20 called flows still
  give one process.
- Adapter services become connector operations. Java services become Groovy (REVIEW).
  WmPublic built-ins become native map functions or shapes.
- Legacy REST folders (`_get`, `_post`, ...), REST / web-service descriptors and messaging
  triggers give the trigger. Scheduled tasks aren't stored in packages: a startup service that
  registers one with `pub.scheduler` is read; otherwise an entry service has an **unknown
  trigger** and its `MAIN_` is built with no listener or schedule. Say how it is started.
- An INVOKE of a service in another package is a placeholder process until you add that package or tell
  `/migration-plan` how the call is replaced (for example, by an existing Boomi process).

**Celigo**
- Export complete integrations, including scripts. A missing hook script becomes a placeholder process.
- A flow with no schedule, no webhook source and no preceding flow has an unknown trigger.
- Lookups become map functions or a Cross Reference. Delta exports become `lastsuccessful` date
  parameters. `proceedOnFailure` becomes a per-document Try/Catch path.

**TIBCO** (draft mapping)
- A mapper with no input bindings in the export becomes a placeholder process, so re-export with bindings.
- Checkpoints / XA need an agreed recovery design.
- Call Process targets outside the project become placeholder processes. Add the library
  project to replace them with the real logic.
- SAP, Salesforce and other adapter / plugin activities are looked up in the official SAP /
  Salesforce / Boomi documentation before they count as missing.
- Export the **whole** project:
  - BW 5: the Designer project folder in multi-file format (with `vcrepo.dat`,
    `defaultVars/`, shared resources and `.serviceagent` files);
  - BW 6: the application module plus its `.application` project and any shared modules
    (`META-INF/module.bwm`, `Resources/`, `Service Descriptors/`).

  An EAR or module JAR also works: it is unpacked automatically.

**Java / .NET / Python microservices**
- One `MAIN_` per endpoint, job or listener. A controller's endpoints form one API Service
  Component.
- WebSocket / SSE, ML inference, session state and OS calls are RED (BLOCKER until redesigned).
- Request / response types missing from the repo, unnamed HTTP target systems, and logic in
  external libraries are missing logic: placeholder processes, or a blocked integration when
  that is most of it.
- Health endpoints are usually dropped. Hard-coded secrets are reported by location (never
  echoed); rotate them.

**TDD**
- Start from `templates/tdd-input-template.md`, using `Integration:` / `Common:` headings,
  numbered process steps and a mapping table, or an Excel / CSV sheet named after the integration.
- Ambiguous steps, systems, schemas or mapping rules become placeholder processes (a blocked
  integration when most of it is unclear); a missing trigger builds `MAIN_` without a listener.
- Markdown and Word parse most reliably. PDF structure is reconstructed and flagged for
  verification.
- `/document` produces the as-built TDD, including any deviations from the source TDD.

---

## Where things live

| What | Where |
|---|---|
| Session (source, project, short name, repo commit) | `.migration-staging/_inventory/session.json` |
| Inventory, analysis report, selection | `.migration-staging/_inventory/` |
| As-is documents and draw.io diagrams | `.migration-staging/<plan-key>/AsIs/` (copied to `Documentations/as-is/` at Step 0) |
| Feasibility report | `.migration-staging/<plan-key>/MigrationPlan/feasibility-report.md` |
| APIM plan, OpenAPI, APIM log | `migration-output/<folder>/MigrationPlan/apim-plan.json`, `Documentations/apim-plan.md`, `Documentations/openapi.json`, `logs/apim-log.md` |
| IR, coverage, readiness, gap report, handlers, blueprints | `.migration-staging/<plan-key>/MigrationPlan/` (copied into each interface folder at Step 0) |
| Generated components | `migration-output/<ProjectShort>_<Interface>/{processes,connections,profiles,maps,properties}/` |
| Shared components | `migration-output/<ProjectShort>_Shared/` |
| Registry, placeholders, project metadata | `migration-output/<folder>/MigrationPlan/` |
| Validation report, generation summary, deploy / debug logs, activity | `migration-output/<folder>/logs/` |
| Tests and Postman collections | `migration-output/<folder>/TestCases/` |
| Documentation | `migration-output/<folder>/Documentations/` |
