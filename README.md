# Common Boomi Migration Companion

> One GitHub Copilot–native workspace for moving integrations to **Boomi AtomSphere** from any
> of these sources:
> - IBM IIB / App Connect Enterprise, IBM webMethods, TIBCO BusinessWorks and Celigo integrator.io;
> - Java / .NET / Python microservices;
> - a **Technical Design Document** (TDD), when there is no legacy code.
>
> Built for the LTM Interop Team / Center for Enablement. Repository / folder
> name: `common-boomi-migration-companion`.

It is a single framework, not one tool per platform. Each source has its own parser. Everything
after parsing is shared:
- a common Intermediate Representation (IR);
- gap analysis;
- blueprint;
- dependency-resolved generation and push;
- a production quality gate;
- automatic validation;
- documentation.

It runs entirely on GitHub Copilot's own customisation features in VS Code (Copilot Chat,
Agent mode):
- prompt files in `.github/prompts/` (the slash commands);
- the `/setup-environment` Agent Skill in `.github/skills/`, which checks and sets up the
  workspace;
- workspace settings, recommended extensions and tasks in `.vscode/`;
- custom instructions in `.github/copilot-instructions.md`;
- per-source guides in `.github/sources/`;
- the design standard in `.github/boomi-production-standards.md`.

The official Boomi Agent Skill supplies platform knowledge. No Claude Code or Claude plugin is
required.

---

## Contents

- [What it does](#what-it-does)
- [Supported sources](#supported-sources)
- [How it works](#how-it-works)
- [Design principles](#design-principles)
- [Migration journey](#migration-journey)
- [Slash commands](#slash-commands)
- [What each parser extracts](#what-each-parser-extracts)
- [Gaps: blockers vs placeholders](#gaps-blockers-vs-placeholders)
- [Production design standard](#production-design-standard)
- [Common error and audit handlers](#common-error-and-audit-handlers)
- [Output folders](#output-folders)
- [Quick start](#quick-start)
- [Configuration (.env)](#configuration-env)
- [Repository layout](#repository-layout)
- [Scripts](#scripts)
- [Official Boomi Companion skill](#official-boomi-companion-skill)
- [Documentation](#documentation)
- [License](#license)

---

## What it does

1. **Connects to the source.** Files are copied into the repo (`/source-connect`) or a Git
   repository is cloned (`/repo-connect`).
2. **Parses it thoroughly.** Flow structure in execution order, field-level mappings,
   connections, contracts, triggers, and the shared logic between integrations.
3. **Finds every gap before anything is built,** and classifies it:
   - **LOOKUP:** a detail of a well-known application (Salesforce, SAP, ...), looked up in the
     official vendor and Boomi documentation before it can count as missing;
   - **missing logic:** built as a placeholder process with a note, unless most of the
     integration is unknown (then **BLOCKED**);
   - **PLACEHOLDER:** a connection or environment value;
   - **REVIEW:** needs architect sign-off.
4. **Applies industry-standard defaults instead of asking.** Retries, timeouts, error
   behaviour, idempotency, ordering, paging, process options, handlers and folder names follow
   Boomi best practice. Each is listed as a numbered consideration in the plan, and the
   architect changes any of them with `MODIFY PLAN`.
5. **Designs each integration from Boomi's perspective** (not as an as-is copy), as one
   `MAIN_` process per integration plus `Common_` subprocesses for shared logic. It proves
   that nothing in the source was missed (coverage check).
6. **Generates production-grade components** with Try/Catch, metadata auditing, the project's
   common error and audit handlers, and placeholders for unknown values only.
7. **Pushes them in dependency order.** Real componentIds are substituted into the components
   that depend on them, and the quality gate refuses anything below standard.
8. **Validates automatically,** then deploys and documents on request.
9. **Optionally documents the source as-is** (`/as-is-doc`), checks **Boomi feasibility**
   against the official references (`/feasibility-study`), and puts the deployed APIs under
   **Boomi API management** (`/boomi-apim`).

## Supported sources

| Source | Folder | Connect | Input |
|---|---|---|---|
| IBM IIB / ACE | `iib-source/<app>/` | `/source-connect` → 1 | `.msgflow`, `.subflow`, `.esql`, JavaCompute `.java`, DFDL / XSD |
| IBM webMethods | `webmethods-source/<project>/` (one or more packages, an IS `packages` folder, a repository or package ZIPs) | `/source-connect` → 2 | `manifest.v3`, `ns/**/node.ndf`, `flow.xml`, `java.frag` + `code/source`, adapter services, document types, triggers, REST resources, and the common / utility packages the integrations call |
| Celigo integrator.io | `celigo-source/<integration>/` | `/source-connect` → 3 | `integration.json`, `flows/`, `exports/`, `imports/`, `connections/`, `scripts/` (Flow Builder and legacy flows) |
| TIBCO BusinessWorks 5.x / 6.x | `tibco-source/<project>/` | `/source-connect` → 4 | `*.process` (BW5), `*.bwp` (BW6), `*.substvar`, shared resources, XSD / WSDL |
| Technical Design Document | `tdd-source/<project>/` | `/source-connect` → 5 | `.md`, `.docx`, `.pdf`, plus `.xlsx` / `.csv` data-mapping sheets (template: `templates/tdd-input-template.md`) |
| Java / .NET / Python microservice | `microservice-source/<service>/` | `/source-connect` → 6, **or** `/repo-connect <git-url>` | Spring / JAX-RS, ASP.NET Core / minimal APIs / Azure Functions, FastAPI / Flask / Celery / APScheduler, plus build and config files |

Each source has its own guide, so one platform can be changed without affecting the others:
- [`iib.md`](.github/sources/iib.md);
- [`webmethods.md`](.github/sources/webmethods.md);
- [`celigo.md`](.github/sources/celigo.md);
- [`tibco.md`](.github/sources/tibco.md) (draft mapping, not covered by the authoritative mapping document);
- [`microservice.md`](.github/sources/microservice.md);
- [`tdd.md`](.github/sources/tdd.md).

The authoritative mapping specification for IIB, webMethods and Celigo is
[`references/migration-mapping/celigo-webmethods-iib-mapping.md`](references/migration-mapping/celigo-webmethods-iib-mapping.md).

## How it works

```
   iib_ir_adapter  webmethods_parser  celigo_parser  tibco_parser  microservice_parser  tdd_parser
          \               |                 |             |                |               /
           +--------------+-----------------+-------------+----------------+--------------+
                                              |
                        Common Intermediate Representation (scripts/common_ir.py)
                  steps (with structure) · field mappings · connections · contracts ·
                  consolidation (one MAIN_ per integration, Common_ for shared logic) · gaps
                                              |
     asis_doc (/as-is-doc) · feasibility_report (/feasibility-study, cites references/)
                                              |
       build_readiness ─ coverage_verifier ─ handler_config ─ blueprint (APPROVE PLAN)
                                              |
    output_layout step0 → generate → process_quality gate → dependency_resolver push
                                              |
                       migration_validator → /deploy → /boomi-apim · /document · /unittest
```

## Design principles

- **Don't guess.** Unknown values become tracked `<PLACEHOLDER_*>` literals. Unknown **logic**
  is never invented: what a well-known application publishes is looked up in its official
  documentation, and what stays unknown is a named, tracked placeholder process.
- **Build what can be built.** An integration with a few logic gaps is built, each gap a
  `PLACEHOLDER_` process with a note (failing loudly by default, refused for PROD). Only an
  integration whose logic is mostly unknown (above C22, default 50%) is not built. No unnamed
  stubs, dummy processes or "TODO" shapes.
- **Redesign for Boomi.** Every source step must be accounted for. How it is built follows
  Boomi best practice, and every redesign is stated in the blueprint.
- **One `MAIN_` process per integration.** It holds all of that integration's logic and
  mappings. Only logic shared by 2+ integrations becomes a `Common_` subprocess.
- **One Map per input message.** Field-level lookups and external calls go inside the map.
- **Standards, not questions.** `/migration-plan` asks nothing: it applies the standard
  defaults ([production standards §8](.github/boomi-production-standards.md)) and lists every one
  as a consideration. `MODIFY PLAN: <id> <change>` changes any of them, several per message.
  After `APPROVE PLAN`, `/migrate` runs end to end, never loops back to planning and never asks
  design questions.
- **Human gates:** `YES MIGRATE` (scope) and `APPROVE PLAN` (design, after any `MODIFY PLAN`
  changes). Deployment is a separate,
  explicit step.
- **Traceability:**
  - every Boomi component maps back to its source step;
  - repository sources record origin, branch and commit SHA;
  - everything is Git-friendly.
- **Self-correcting scripts.** Copilot may fix a failing script (never credentials, gates,
  scoring or validation rules) and logs the fix to `.activity-log/script-fixes.md`.

## Migration journey

| Step | Command | Result |
|---|---|---|
| 1. Connect | `/source-connect` or `/repo-connect` | The platform and folder are chosen (or a repo cloned), and the project short name used as folder prefix is defaulted (consideration C01). Writes `.migration-staging/_inventory/` |
| 2. Analyze | `/analyze` | The IR is saved, with per-integration GREEN / AMBER / RED scores, the flow outline and the gap report (BUILDABLE / REVIEW / BLOCKED) |
| 2a. Document as-is (optional) | `/as-is-doc` | Overview and one page per integration with a simple flow diagram, steps, ingress / egress and downstream calls; draw.io diagrams on request |
| 2b. Feasibility (recommended) | `/feasibility-study` | Per-integration verdict checked against the Boomi references, with complexity, blockers, conditions and indicative effort |
| 3. Select | `/select-flows` | The scope for this wave, by number, range, controller or score. Gate: **`YES MIGRATE`** |
| 4. Plan | `/migration-plan` | Standard defaults applied (no questions), the considerations list, the blueprint for each interface and a passing coverage check. Change anything with **`MODIFY PLAN`**. Gate: **`APPROVE PLAN`** |
| 5. Migrate | `/migrate` | Step 0 creates the output folders. Components are generated, quality-gated and pushed in dependency order, then validated automatically |
| 6. Re-push | `/push` | Choice-driven re-push of pending, new, changed or single components |
| 7. Deploy | `/deploy` | STG, then PROD. Checks by API that the handler Process Route is deployed and that no placeholder credentials remain; sets environment extensions and schedules through the Platform API; refuses PROD while a placeholder process remains |
| 7a. API management | `/boomi-apim` | APIM plan with defaults (`MODIFY APIM`, `APPROVE APIM`): gateway plan, authentication, consumers and keys; or an API Control Plane product, or Cloud API Management service |
| 8. Test & document | `/unittest`, `/document` | Test cases and API test data run on STG through the Platform API (execution, process log, audit checks), and the TDD / mapping spec / migration report (Markdown or Confluence) |

```
/source-connect | /repo-connect → /analyze [→ /as-is-doc] [→ /feasibility-study] → /select-flows (YES MIGRATE)
   → /migration-plan (defaults → considerations → blueprint → coverage PASS → MODIFY PLAN … → APPROVE PLAN)
   → /migrate (Step 0 folders → generate → quality gate → push → validate)
   → /push (only if needed) → /deploy → /boomi-apim (API integrations) → /unittest · /document · /debug
```

## Slash commands

All commands run in Copilot Chat with **Agent** selected. Text after a command is passed as
its arguments (e.g. `/deploy OrderMgmt_CreateOrder --env stg`).

| Command | Purpose |
|---|---|
| `/setup-environment` | Check and set up Python, `.venv` and packages, `.env` and handler settings, VS Code settings, prompt files and skills; optional Boomi connection test. Reports READY / NOT READY |
| `/source-connect` | Pick a source platform and subfolder (detected when unambiguous). Defaults the project short name used as output-folder prefix |
| `/repo-connect` | Clone a Git repo (or copy a local checkout) into the platform's source folder: shallow, git-ignored, commit SHA recorded. Then continues like `/source-connect` |
| `/analyze` | Parse into the IR, score each integration, write the outline and the gap report |
| `/as-is-doc` | Optional. As-is documentation of the source after `/analyze`, with simple flow diagrams; offers draw.io diagrams (data flows, orchestration, ingress / egress, downstream calls) |
| `/feasibility-study` | Can the selected integrations be built in Boomi? Verdict per integration, checked against the official Boomi references, with complexity, blockers, conditions and indicative effort |
| `/select-flows` | Choose this wave's integrations. Gate: `YES MIGRATE` |
| `/migration-plan` | Apply standard defaults, list the considerations, design the blueprint, pass the coverage check. `MODIFY PLAN` to change; gate: `APPROVE PLAN` |
| `/migrate` | Step 0 folders, then generate, quality-gate, push in dependency order and validate |
| `/mapping` | Build or fix one Boomi Map from the source mappings |
| `/push` | Explicit, choice-driven push |
| `/pull-component` | Pull an existing AtomSphere component to modify it |
| `/deploy` | Package and deploy to STG / PROD; verify, set extensions and schedules through the Platform API |
| `/boomi-apim` | API management for deployed APIs: Boomi API Gateway (plans, authentication, applications, keys), API Control Plane (products, subscriptions) or Cloud API Management. `MODIFY APIM` / `APPROVE APIM` |
| `/unittest` | Test cases and API test data; with `--run`, runs them on STG through the Boomi Platform API and checks the process logs. Postman export optional |
| `/document` | As-built TDD, mapping spec and migration report → Markdown or Confluence |
| `/debug` | Fetch execution records and process logs through the Platform API and map the failure back to the source construct |
| `/marketplace` | Search Boomi Marketplace before hand-building a connector |
| `/sync-references` | Refresh `references/` from `OfficialBoomi/bc-integration` and `bc-apim` (zip files or download) |
| `/tidy` | Clean up stale working files (with confirmation) |

## What each parser extracts

Every parser has a CLI with `--json` (the IR) and `--outline` (a readable step tree):

| Source | Command | Highlights |
|---|---|---|
| IIB / ACE | `python scripts/iib_ir_adapter.py <app> --outline` | **Whole application.** Flows in execution order along wired terminals (out / failure / catch / true / false / label), with node settings. Subflows are folded in or become `Common_`. ESQL `SET` statements become field mappings (REFERENCE aliases and `FOR` loops resolved), along with conditions, database operations, PROPAGATE, THROW and EXTERNAL properties. JavaCompute is classified. |
| webMethods | `python scripts/webmethods_parser.py <folder> --outline` | Every package in the folder (packages folder, repository, package / ABE ZIPs) in one call graph; common / utility packages and folders are library code (`Common_` when shared, never an entry). `manifest.v3` read as XML (startup, `requires`). Every node classified (flow, Java, adapter, connection, document type, trigger, web-service / REST descriptor, REST folder, notification). FLOW tree with BRANCH / LOOP / REPEAT / SEQUENCE / TRY / CATCH / FINALLY / EXIT detail. MAPCOPY / MAPSET / transformers become field mappings; global variables become placeholders. Java services linked to their `code/source` class. Triggers, REST folders, descriptors and startup-registered schedules become entry points. |
| Celigo | `python scripts/celigo_parser.py <dir> --outline` | Flow Builder `pageGenerators` / `pageProcessors` / routers and branch filters / response mapping / `_runNextFlowIds` chaining. Mappings (fields, lists, v2, constants, lookups). Hooks are resolved to their scripts. Shared exports and imports are reported. |
| TIBCO BW5 / BW6 | `python scripts/tibco_parser.py <project> --outline` | Call graph across processes. Transition order with XPath / otherwise / error paths. Mapper input bindings (`value-of`, `for-each`, `if`) become field mappings. Activity config such as SQL, destinations and URLs (never credentials). |
| Microservice | `python scripts/microservice_parser.py <dir> --outline` | Endpoints, scheduled jobs and listeners, and the code each reaches (two levels). Outbound I/O, decisions and loops, `@Transactional`. DTO fields, MapStruct / AutoMapper / setter mappings, `@ControllerAdvice` / `HTTPException` status mapping. OpenAPI specs. Config keys only, never values. Per-endpoint score. |
| TDD | `python scripts/tdd_parser.py <dir>` | `Integration:` / `Common:` sections, trigger, process-flow steps, mapping tables or Excel / CSV mapping sheets, systems, data contracts, error handling, test scenarios. Word / PDF structure is rebuilt. |

## Gaps: blockers vs placeholders

`/analyze` runs `coverage_verifier.py gaps`, which calls `build_readiness.py`. That writes
`readiness.json` and `gap-report.md`:

| Severity | Meaning | Result |
|---|---|---|
| **LOOKUP** | A gap that names a well-known application (`scripts/known_apps.py`: Salesforce, SAP, SuccessFactors, ServiceNow, Workday, NetSuite, Dynamics 365, AWS, Azure, Kafka, IBM MQ, NATS and more) | Looked up in `/analyze`: local Boomi references, then the vendor's and Boomi's official documentation on the web. Found → resolved, with the source. Not found → missing logic. `APPROVE PLAN` waits until none is pending |
| **PLACEHOLDER_PROCESS** | Missing logic: source/target system, data contract, a step's behaviour, mapping rules, a called service / subflow / module / script that isn't there | **Built automatically** as a `PLACEHOLDER_<Subject>_<gap id>` subprocess in the missing step's place, with a note; the rest of the integration is built. It raises an error until replaced (a checkpoint's passes documents through). `/deploy` refuses PROD while one remains |
| **BLOCKER** | Most of an integration's logic is unknown (above C22, default 50% of its steps), nothing to put a placeholder in (no source, unreachable flow, no business logic found), RED patterns, or a gap the architect kept blocking | The integration is **not built**. It is listed with what the architect must supply |
| **PLACEHOLDER** | Connection properties, credentials, endpoints, environment / process-property values | Built with `<PLACEHOLDER_*>` values and tracked in the validation report |
| **REVIEW** | Custom code that is present and will be translated, built-ins, Common_ candidates, health endpoints, PDF-reconstructed text | Built with the standard handling for its category, listed as a consideration (change it with `MODIFY PLAN`) |
| **INFO** | Defaults applied (e.g. standard error handling) | Informational |

A BLOCKED `Common_` blocks every integration that uses it. Project-wide gaps apply to all
integrations unless `MODIFY PLAN: <gap id> applies to MAIN_x` narrows them. Gaps are not
asked one by one: the plan lists each with what it needs, and
`MODIFY PLAN: <gap id> <information>` supplies it. Missing logic is never defaulted.

Change the rule with `MODIFY PLAN`: `<gap id> block` keeps one gap blocking (no placeholder),
`C22 70%` changes the threshold, and `<gap id> placeholder` (or `all blockers placeholder`)
forces placeholders on an integration that is blocked because most of it is unknown. A
placeholder process is:
- named and labelled `[PLACEHOLDER-PROCESS]`;
- tracked in the gap report and the validation report;
- wired into the caller, so replacing it later changes only that subprocess.

`MODIFY PLAN: <gap id> <information>` replaces it, and `MODIFY PLAN: <gap id> reset` undoes the
override. A missing source or an unreachable flow can't take one, because there's no step to
stand in for.

### Changing the plan

```
MODIFY PLAN: C09 5 retries with 30 s back-off for MAIN_NightlySync; C01 OrderMgmt
MODIFY PLAN: G64706d Match ERP orders to CRM accounts by customerNo; skip CANCELLED orders
MODIFY PLAN: G9ef0ab applies to MAIN_NightlySync
MODIFY PLAN: C03 error handler Process Route 1a2b…, key ERROR, property map …
APPROVE PLAN
```

Each change runs `plan_considerations.py set` / `scope` (and, for handlers, updates `.env` and
re-runs `handler_config.py auto`). Copilot then shows only what changed.

## Production design standard

[`.github/boomi-production-standards.md`](.github/boomi-production-standards.md) is applied to
every design and enforced by `scripts/process_quality.py` before every push:

- **`LISTENER_<Name>`** (API / listener triggers only): a thin WSS / API Service Component.
  It calls `MAIN_` (Passthrough, with Success / Error return paths) and maps errors to 4xx / 5xx.
- **`MAIN_<Name>`:**
  - execution context;
  - **AUDIT START**;
  - process-wide Try/Catch around the business logic;
  - **AUDIT END**;
  - a catch path with **AUDIT ERROR** and the **ERROR HANDLER**.

  Every audit and handler call sits on its own Branch path, so a handler can never alter the
  business document.
- **`Common_<Name>`** (shared logic): Passthrough start, Try/Catch, re-throws to the caller.
- **Behaviour:**
  - retries sit at connector level;
  - business rules use Decision + Exception;
  - idempotency, volumes / paging and process options are decided on purpose;
  - auditing is metadata-only and never logs payloads.
- **Quality gate:** it blocks a push when Try/Catch, an audit slot or a handler slot is
  missing, or when a path is unwired. It also blocks a Process Route id without the
  `resource::rout:` prefix, a Stop without `continue`, skeleton or TODO content, and
  hard-coded secrets.
- **Naming:**
  - processes: `LISTENER_` / `MAIN_` / `Common_`;
  - LTM convention for the rest: `CONN_<System>`, `MAP_<Source>_TO_<Target>`,
    `<Entity>_<Direction>_<Format>`, `PP_`, `XREF_`, `CACHE_`, `ROUTE_`, `EXT_`.

## Common error and audit handlers

Projects that already have a common error handler and/or audit handler call them through a
**Process Route**. Configure them once in `.env`:

```
ERROR_HANDLER_MODE=process_route          # or placeholder (no handler) — blank = placeholder slots by default
ERROR_HANDLER_PROCESS_ROUTE_ID=<guid>
ERROR_HANDLER_ROUTE_KEY=<key>
AUDIT_HANDLER_MODE=process_route
AUDIT_HANDLER_PROCESS_ROUTE_ID=<guid>
AUDIT_HANDLER_ROUTE_KEY=<key>             # or AUDIT_HANDLER_ROUTE_KEY_START / _END / _ERROR
HANDLER_PROPERTY_MAP=integration_name=dpp:DPP_INTEGRATION;status=dpp:DPP_STATUS;error_message=dpp:DPP_ERROR;...
CORRELATION_ID_SOURCE=execution_id        # or ddp:<name> / dpp:<name>
```

```
python scripts/handler_config.py status
python scripts/handler_config.py verify --flow-name <plan-key>   # pulls the Process Route, checks the keys exist
```

- **Placeholder mode:** when a project has no handlers, every slot is a labelled
  `[PLACEHOLDER] AUDIT START|END|ERROR` / `[PLACEHOLDER] ERROR HANDLER` Notify, with the same
  metadata. It is reported for replacement.
- **Frozen config:** the verified configuration is frozen in `MigrationPlan/handlers.json` at
  plan time. `/migrate` only reads that file.

## Output folders

`migration-output/` contains **only `.gitkeep`** until a migration runs. Analysis and planning
work in `.migration-staging/`. `/migrate` **Step 0**
(`python scripts/output_layout.py step0 --plan-key <key>`) then creates one folder per approved
interface:

```
migration-output/
  OrderMgmt_CustomerOrder/        <ProjectShort>_<Interface>  (no prefix for a standalone interface)
    processes/  connections/  profiles/  maps/  properties/
    MigrationPlan/                blueprint, plan files, project.json, component-registry.json, placeholders.json
    TestCases/                    test cases, API test data, Postman collections
    Documentations/               TDD, mapping spec, migration report
    logs/                         activity.jsonl, generation summary, validation report, deploy / debug logs
  OrderMgmt_Shared/               Common_ subprocesses and connections / profiles shared by 2+ interfaces
```

- **Prefix:** `<ProjectShort>` defaults to the source subfolder's short name at connect time and
  can be changed with `MODIFY PLAN: C01 …` until Step 0.
- **Interface name:** `<Interface>` is the `MAIN_` name without the prefix.
- **Blocked interfaces** get no folder.
- **Shared components** are pushed first and resolved across folders.

## Quick start

You need VS Code (current release) with GitHub Copilot, and Python 3.10 – 3.14 (tested on
3.14). PowerShell isn't needed: on Windows the workspace uses Command Prompt.

1. Open the workspace root in VS Code (`code .` or **File → Open Folder…**) and choose
   **Trust** when asked.
2. Install the recommended extensions when prompted: GitHub Copilot Chat, Python, Pylance.
3. Open Copilot Chat, switch the mode to **Agent**, and run **`/setup-environment`**. It
   creates `.venv`, installs `requirements.txt`, creates `.env` from the template, and checks
   everything else.
4. Select the `.venv` interpreter (`Ctrl+Shift+P` → **Python: Select Interpreter**), fill in
   `.env` yourself, and run `/setup-environment` again to test the Boomi connection.
5. Reload the window. Type `/` in chat: all 20 commands should be listed.
6. Add a source (e.g. copy a package to `webmethods-source/OrderPkg/`), then run
   `/source-connect` (or `/repo-connect <git-url>`) and `/analyze`.

Without chat, the same setup runs from the terminal:

```bash
python scripts/setup_environment.py --fix        # or: py -3.14 scripts\setup_environment.py --fix
python scripts/setup_environment.py --test-auth
```

Full setup: [`SETUP-AND-EXECUTION.md`](SETUP-AND-EXECUTION.md). Full walkthrough: [`GUIDE.md`](GUIDE.md).

## Configuration (.env)

| Group | Keys |
|---|---|
| Boomi API | `BOOMI_API_URL`, `BOOMI_USERNAME`, `BOOMI_API_TOKEN` (raw; encoded at runtime), `BOOMI_ACCOUNT_ID`, `BOOMI_TARGET_FOLDER`, `BOOMI_ENVIRONMENT_ID_STG`, `BOOMI_ENVIRONMENT_ID_PROD`, `BOOMI_TEST_ATOM_ID` |
| Handlers | `ERROR_HANDLER_*`, `AUDIT_HANDLER_*`, `HANDLER_PROPERTY_MAP`, `CORRELATION_ID_SOURCE`, `HANDLER_WAIT`, `*_ABORT_ON_FAILURE` |
| Confluence (optional) | `CONFLUENCE_BASE_URL`, `CONFLUENCE_SPACE_KEY`, `CONFLUENCE_USER`, `CONFLUENCE_API_TOKEN` |
| API management (optional) | Boomi API Gateway: the `BOOMI_*` credentials, nothing else. API Control Plane: `ACP_BASE_URL`, `ACP_TOKEN` (both optional). Cloud API Management: `CAM_API_KEY`, `CAM_API_SECRET`, `CAM_USERNAME`, `CAM_PASSWORD`, `CAM_AREA_UUID`, `CAM_API_URL`, `CAM_QPS` |

Rules:
- `.env` is gitignored.
- Credentials never appear in generated components.
- Repository URLs never carry credentials (`/repo-connect` refuses them).
- Sources are not configured here: they live in the source folders.

## Repository layout

```
.github/
  copilot-instructions.md          shared knowledge base (auto-read by Copilot)
  boomi-production-standards.md    the production design standard
  sources/                         per-source guides: iib, webmethods, celigo, tibco, microservice, tdd
  prompts/                         slash commands (*.prompt.md)
  skills/                          Agent Skills: setup-environment, as-is-doc, boomi-apim
.vscode/                           settings (prompt files, skills, instructions), recommended extensions, tasks
iib-source/  webmethods-source/  celigo-source/  tibco-source/  microservice-source/  tdd-source/
.migration-staging/                analysis + plan before Step 0 (session, inventory, IR, gaps, blueprints)
migration-output/                  only .gitkeep until /migrate Step 0
scripts/                           Python automation (see below)
templates/                         blueprint, as-built TDD, TDD input, mapping spec
references/                        Boomi Companion references (bc-integration; apim/ from bc-apim) + the migration mapping spec
preferred_connections.md           connection reuse registry
requirements.txt                   Python packages (installed into .venv by /setup-environment)
.env.template                      configuration template
```

## Scripts

| Area | Scripts |
|---|---|
| Environment | `setup_environment.py` (check / `--fix` / `--test-auth`; used by `/setup-environment`) |
| Source parsers | `iib_ir_adapter.py` (+ `iib_msgflow_parser.py`, `iib_esql_parser.py`, `iib_javacompute_scanner.py`, `iib_dfdl_parser.py`, `iib_scorer.py`), `webmethods_parser.py`, `celigo_parser.py`, `tibco_parser.py`, `microservice_parser.py`, `tdd_parser.py` |
| Shared model | `common_ir.py` |
| Connect & layout | `repo_connect.py`, `output_layout.py` (session, project short name, plan key, Step 0), `scaffold.py` (manual folder creation) |
| Gaps, defaults & coverage | `build_readiness.py` (incl. `apply-defaults`, `attribute`), `plan_considerations.py`, `coverage_verifier.py` |
| Handlers & quality | `handler_config.py`, `process_quality.py` |
| Build & push | `component_registry.py`, `placeholder_registry.py`, `placeholder_process.py` (placeholder processes for missing logic), `known_apps.py` (well-known applications and their official documentation), `dependency_resolver.py` (incl. cross-folder dependencies and the quality gate), `boomi_push.py`, `boomi_pull.py` |
| Validate & operate | `migration_validator.py`, `boomi_deploy.py`, `boomi_undeploy.py`, `boomi_platform.py`, `boomi_logs.py`, `boomi_folder.py`, `boomi_branch.py`, `boomi_marketplace.py`, `boomi_env_check.py` |
| Analysis outputs | `asis_doc.py` (`/as-is-doc`, Mermaid + draw.io), `feasibility_report.py` (`/feasibility-study`) |
| API management | `apim.py` (`/boomi-apim`: gateway, acp, cam, plus design / openapi / apply) |
| References | `sync_references.py` (`/sync-references`) |
| Test & document | `export_postman.py`, `confluence_push.py` |

### Boomi Platform API operations (no Boomi UI steps)

`boomi_platform.py` does through the AtomSphere Platform API what would otherwise mean opening
the Boomi UI:

| Instead of | Command | API |
|---|---|---|
| Test mode | `execute --flow-name <f> --process <MAIN_x> --logs --expect "AUDIT START"` | ExecutionRequest, ExecutionRecord/async, ProcessLog |
| Running Postman by hand | `api-test --folder <TestCases/...> --env stg` | Shared web server call, then ExecutionRecord |
| Process Reporting | `executions --flow-name <f> --process <MAIN_x> --status ERROR`, `logs --execution-id <id>` | ExecutionRecord query, ProcessLog |
| Checking Deployed Processes | `deployments --flow-name <f> --component <name> --env stg` | DeployedPackage query |
| Runtime Management | `atoms --env stg` | EnvironmentAtomAttachment, Atom |
| Environment Extensions dialog | `extensions template` / `apply` / `get` | EnvironmentExtensions |
| Scheduling dialog | `schedule get` / `set` / `off` | ProcessSchedules, ProcessScheduleStatus |

Tests and executions run on STG only; extension and schedule changes are dry runs until
`--apply`, and PROD also needs `--confirm-prod`. Secret extension values are read from `.env`
keys at call time and never printed. A few things have no Boomi API and remain short UI steps,
listed where they come up: API Gateway policies, creating an Authentication Source, detaching
a plan, uploading certificates and the OAuth 2.0 grant.

## Official Boomi Companion material

The Boomi platform knowledge comes from the official Boomi Companion repositories, synced into
`references/` with `/sync-references` (`scripts/sync_references.py`, from downloaded `.zip`
files or straight from GitHub):

| Repository | What is synced | Used by |
|---|---|---|
| [`OfficialBoomi/bc-integration`](https://github.com/OfficialBoomi/bc-integration) | `skills/boomi-integration/references/` → `references/` (steps, components, guides, platform entities, `BOOMI_THINKING.md`) | `/feasibility-study`, `/migration-plan`, `/migrate`, `/debug` |
| [`OfficialBoomi/bc-apim`](https://github.com/OfficialBoomi/bc-apim) | API Gateway, API Control Plane and Cloud API Management references → `references/apim/` | `/boomi-apim` |

`references/.last-sync` records the date and skill versions (currently boomi-integration 1.0.116
and the APIM skills 0.0.3).

Both upstream repositories are Claude Code plugins whose tools are **bash scripts**. This
workspace doesn't install or run them: its own Python scripts do the same work on Windows
(Command Prompt), macOS and Linux. Examples are `boomi_push.py`, `boomi_deploy.py` and
`apim.py`, the port of the three APIM skills. Rules added upstream are carried over, such as
refusing to push certificate components or OAuth 2.0 connections. Don't copy the upstream
skill folders into `.github/skills/` on a machine without bash, or Copilot may try to run
their `.sh` commands.

This companion also absorbs the Java / .NET / Python capability of the earlier
[`aina-services-interop-boomi-companion`](https://github.com/Ritankar07/aina-services-interop-boomi-companion)
workspace. That covers `/repo-connect`, API discovery and scoring, and Postman test collections.
It keeps the same credential model, Boomi-side scripts and governance gates.

## Documentation

- [`GUIDE.md`](GUIDE.md): end-to-end walkthrough of a migration wave.
- [`SETUP-AND-EXECUTION.md`](SETUP-AND-EXECUTION.md): installation, configuration, troubleshooting.
- [`.github/boomi-production-standards.md`](.github/boomi-production-standards.md): design standard.
- [`.github/sources/`](.github/sources/): per-source migration guides.
- Source folder READMEs: how to lay out each source's files.
- [`templates/`](templates/): blueprint, TDD input template, as-built TDD, mapping spec.

## License

Custom-built for LTM internal use. The Boomi Companion reference material under `references/`
is licensed under BSD-2-Clause by Boomi: see `references/LICENSE-bc-integration.txt`
([bc-integration](https://github.com/OfficialBoomi/bc-integration/blob/main/LICENSE)) and
`references/apim/LICENSE-bc-apim.txt` ([bc-apim](https://github.com/OfficialBoomi/bc-apim/blob/main/LICENSE)).
`scripts/apim.py` is a Python port of the bc-apim scripts.
