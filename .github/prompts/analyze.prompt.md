---
name: analyze
description: "Parse all source artifacts for the connected platform and score GREEN/AMBER/RED via the common IR"
agent: agent
---

# /analyze

## Goal
Run the full parsing + scoring pipeline over everything found by `/source-connect`, for
whichever platform was selected (IIB, webMethods, Celigo, TIBCO, or a TDD), building a
`common_ir.IntegrationIR` per flow/service/integration either way, and present a single
scored inventory the architect can act on with `/select-flows`.

## Source guide (load first)
Take the session's `source_type` (set by `/source-connect`; also the `source_type` in `.migration-staging/_inventory/session.json`, also the first line of `.migration-staging/_inventory/repo-inventory.md`), then load
**`.github/sources/<source_type>.md`** (`iib`, `webmethods`, `celigo`, `tibco`, `tdd` or `microservice`) before doing
anything else. It holds that platform's artifact model, construct→Boomi tables, scoring,
redesign guidance and placeholder rules. Never apply another platform's guide.

## Steps

1. If no inventory exists yet, run the equivalent of `/source-connect` first.

2. Dispatch on the session's `source_type`:

   **IIB** (`source_type == "iib"`): `python scripts/iib_ir_adapter.py <app-folder> --outline [--json]`
   parses the **whole application**: every `.msgflow` / `.subflow`, ESQL module, JavaCompute
   class and DFDL / XSD schema.
   - **Flows:** each flow becomes an execution-order outline that follows the wired terminals
     (out / failure / catch / true / false / label), with node settings: queue names, URLs,
     data sources, filter expressions, label names.
   - **Integrations:** flows with an input node (MQ / HTTP / SOAP / WS / REST / JMS / File /
     Timeout / Kafka …) are integrations. Subflows used once are folded in; subflows used by
     2+ flows become `Common_` subprocesses.
   - **ESQL:** each Compute / Filter node is linked to its module, and the module's logic
     becomes field-level IR mappings:
     - SET target ← source, typed copy / constant / function / expression, with REFERENCE
       aliases and FOR-loop scope resolved and domain prefixes stripped;
     - IF / WHEN conditions;
     - database operations (INSERT / UPDATE / DELETE / SELECT / PASSTHRU);
     - PROPAGATE terminals and THROW messages;
     - EXTERNAL variables, which become process properties.
   - **JavaCompute:** classified as pure mapping / algorithm / data processing / external I/O.
   - **Blockers:** a missing ESQL module, Java class, subflow or CALLed procedure, and
     unrecognised node types.
   `iib_scorer.py` is still available per artifact.

   **webMethods** (`source_type == "webmethods"`): `scripts/webmethods_parser.py <folder> --outline`
   on the project folder, not one package. It finds **every package** inside (a single package,
   an IS `packages` folder, a repository such as `assets/IS/Packages/<Pkg>`, or package / ABE
   composite ZIPs), skips product packages (`Wm*`), and parses them into **one call graph**, so
   flows in a common / utility / framework package that other packages call become `Common_`
   subprocesses, not gaps. It reads `manifest.v3` as XML (startup services, `requires`),
   inventories **every node** via `node.ndf` (flow, Java, adapter service, adapter connection,
   document type, messaging trigger, web-service / REST descriptor, legacy REST folder,
   adapter notification) and parses every `flow.xml` **with its structure**:
   - nesting, BRANCH switch and case labels, LOOP arrays, REPEAT (stored as `<RETRY>`) count /
     back-off, SEQUENCE exit-on, TRY / CATCH / FINALLY, EXIT signals and messages, disabled
     steps, step comments; an unknown step type is reported and its children still read;
   - the full content of every MAP: field copies, constant sets, drops and transformers,
     plus each INVOKE's input/output pipeline maps. These become real field-level IR mappings.

   It also:
   - **Classifies calls.** In-package adapter and Java services are leaf operations
     (connector operation / Groovy), not external calls. WmPublic built-ins get their native
     Boomi equivalent.
   - **Detects triggers.** Services referenced by triggers and web-service descriptors are
     listener entry points.
   - **Reads contracts.** Document-type fields and service signatures become contracts.
   - **Names readably.** `MAIN_CreateOrder`, `Common_Audit`.

   Use the `--outline` step tree as the source picture: it is what the redesign starts from.
   Six-dimension scoring per `scripts/common_ir.py`.

   **Celigo** (`source_type == "celigo"`): `python scripts/celigo_parser.py <dir> --outline` reads
   Flow Builder flows: `pageGenerators` (sources), `pageProcessors` (lookups and imports),
   `routers` with branch input filters, and response mappings. Legacy `_exportId` /
   `_importIds` flows are read too.
   - **Integrations:** each enabled flow is one integration, `MAIN_<Flow>`. Flows started only
     by another flow's `_runNextFlowIds` are folded into it (single caller) or become `Common_`.
   - **Per export / import:** adaptor type and endpoint / query / object, delta, paging,
     filters and transform rules, and the connection (name and type only, never secrets).
   - **Mappings:** fields, lists, mapping v2, hard-coded values and lookups become real IR
     mappings. Response mappings are included.
   - **Hooks:** JS hooks are resolved to their script code and scanned for complexity. A missing
     script is a BLOCKER.
   - **Also reported:** shared exports / imports, disabled flows, and missing exports, imports,
     scripts or next flows.

   **TIBCO** (`source_type == "tibco"`) — `python scripts/tibco_parser.py <project> --outline`
   parses BW 5.x Designer projects and BW 6.x / CE modules (the full list of artifacts is in
   `.github/sources/tibco.md`) into an `IntegrationIR` with the same six-dimension scoring and
   the same call-graph `consolidation` block as webMethods.
   - **Entry points:**
     - processes with a starter: BW 5 event sources and Service Agent operations; BW 6
       `receiveEvent` starters, `pick` / `receive` services and `module.bwm` components;
     - processes that nothing else calls.

     Each gets `trigger_detail` (e.g. `api — POST /orders`, `schedule — timer every 15 Minute`).
     Call Process (BW 5 `processName`, BW 6 `ReferenceWire`) builds the call graph.
   - **Outline:** each process in transition order: XPath / otherwise / error labels, group
     bodies and catch paths (BW 5), link conditions, loops and fault handlers (BW 6).
   - **Mappings:** each activity's own **input bindings** (`xsl:value-of` / `copy-of`,
     `for-each`, `if`) become field-level IR mappings. A mapper with no bindings is a BLOCKER.
   - **Activity config:** BW 6 activity types come from `activityTypeID`. SQL statements,
     destinations, URLs / paths, HTTP methods, file names, timer intervals and operations are
     recorded. Shared resources get their kind and database vendor; global variables / module
     properties are recorded by name. Credentials and values are excluded.
   - **Flagged for the gap report:**
     - unrecognised plugin activities, Call Process outside the project and checkpoints
       (BLOCKER);
     - Java activities, OS commands, adapters and shared variables (REVIEW).
   - **Check the parse:** if an expected process is missing or shows "none (called/manual)",
     look at the outline and the folder structure (`tibco-source/README.md`). The usual cause
     is a partial export: a missing `module.bwm`, `.serviceagent`, library project or shared
     module.

   **TDD** (`source_type == "tdd"`) — `scripts/tdd_parser.py` reads the TDD
   (`.md`/`.txt`/`.docx`/`.pdf`) and any Excel/CSV data-mapping files referenced from it and builds an `IntegrationIR` from its integrations, process
   flows, mappings, systems and data contracts, with the same six-dimension scoring (here a
   measure of **design completeness**) and the same `consolidation` block (one `MAIN_` process per
   integration, `Common_` subprocesses). Ambiguous steps, missing triggers/schemas/credentials/
   error design and undefined common subprocesses go to the gap report. Also re-read the TDD
   yourself: the parser is keyword-based, so list any requirement it misclassified.

   **Microservice** (`source_type == "microservice"`): `scripts/microservice_parser.py <dir> --outline`
   finds every REST endpoint, scheduled job and message listener in Java (Spring, JAX-RS),
   C# (ASP.NET Core controllers, minimal APIs, hosted services, Azure Functions) and Python
   (FastAPI, Flask, Celery, APScheduler). Per entry point it follows the code it reaches
   (injected services, two levels) and records:
   - outbound I/O (HTTP, DB, messaging, file / S3, mail, cache), decisions, loops and try/catch;
   - `@Transactional`;
   - request / response DTO fields and field mappings (MapStruct, AutoMapper, setters,
     property / dict assignments);
   - the error-to-status mapping (`@ControllerAdvice`, `HTTPException`, `NotFound()`).

   Each entry point gets a per-integration GREEN / AMBER / RED with reasons:
   - **RED:** WebSocket / SSE, ML inference, session state, OS calls;
   - **AMBER:** transactions, regex, parallelism, heavy branching.

   One integration per entry point (`MAIN_<Handler>`). I/O service methods reached by 2+
   integrations are proposed as `Common_` (REVIEW). Endpoints of one controller form one API
   Service Component proposal. Config **keys** become placeholders; values are never read.
   Then **read the code yourself** with `@workspace`: the scan is static and best-effort. Add
   anything it missed, such as reflection, dynamic URLs or library base classes.

3. Roll each IR's `complexity.tier` up to a single flow/service/integration-level
   GREEN/AMBER/RED, with the specific dimension(s) and reason(s) that drove it — never just
   the color.

4. Present a table, with columns adapted to the source type but the same spirit as the
   original IIB table:
   - IIB: **Flow | Nodes | ESQL modules | JavaCompute classes | DFDL schemas | Score | Why**
   - webMethods: **Package/Service | FLOW steps | Java services | Document types | Score | Why**
   - Celigo: **Integration/Flow | Steps | JS hooks | Connections | Score | Why**
   - TDD: **Integration | Trigger | Steps | Systems used | Open gaps | Score | Why** (plus the Common-subprocess table)
   - Microservice: **# | Method | Path / Trigger | Handler (file:line) | Score | Boomi equivalent | Why** (numbered across the repo, non-API points included; then the Common-candidate and API-service-group tables)
   - TIBCO: **Integration (entry process) | Source processes folded in | Common subprocesses called | Trigger | Score | Why** (plus a Common-subprocess table, as for webMethods)

5. Write the full report to `.migration-staging/_inventory/analysis-report.md`, including the
   per-artifact/per-dimension detail behind each score, and the source platform used.

6. Prompt: "Next: `/feasibility-study` to check what can be built in Boomi (verdicts,
   blockers, effort), `/as-is-doc` for as-is documentation of the source (optional, with
   draw.io diagrams on request), or `/select-flows` to choose this wave."

## Thorough analysis and gap discovery (all questions are settled HERE, not later)
Analysis is the only place unknowns are discovered. Go through the source completely —
every flow/subflow/service, ESQL/Java/JS body, call, mapping, connection, contract and
schedule/trigger — and list every gap: calls to services/adapters not in the source, missing
connection details, Java/script logic that can't be auto-translated, unreachable or recursive
flows, missing schemas or samples. Then run
`python scripts/coverage_verifier.py gaps --flow-name <name>` (it runs `build_readiness.py`).
That writes `MigrationPlan/readiness.json` and `MigrationPlan/gap-report.md`, which classify
every gap:
- **LOOKUP**: about a well-known application (Salesforce, SAP, ServiceNow, ...: see
  `scripts/known_apps.py`). Look it up before it can count as missing logic (next section).
- **Missing logic** (source/target system, data contract, a step's business logic, mapping
  rules, an unavailable called service): built as a **placeholder process** with a note in that
  step's place, and the rest of the integration is built, while the integration's unknown logic
  is at most the C22 threshold (default 50% of its steps). Above it, or when there is nothing to
  put a placeholder in (no source, unreachable flow, no business logic found), the integration
  is **BLOCKED** and not built. Missing logic is never guessed.
- **PLACEHOLDER**: a connection property, credential, endpoint or environment value. It is built
  as `<PLACEHOLDER_*>`.
- **REVIEW**: built with the standard handling for its category, listed as a plan consideration
  (e.g. custom code that is present and will be translated; an unknown trigger: `MAIN_` is built
  with no listener or schedule).
- **INFO**: informational only.

### Look up well-known applications (before anything counts as a blocker)
Run `python scripts/build_readiness.py lookups --flow-name <name>`. For **every** gap it lists:
1. Read the local Boomi references it names (`references/components/...`, `references/guides/...`).
2. Read the source step's own configuration for the exact name to look up (the SAP function
   module or IDoc type, the Salesforce object and external-ID field, the ServiceNow table, ...).
3. Search the web for the published interface, **official sources only**: the vendor's
   documentation domains in `official_domains` and Boomi's documentation. Use your web search
   tool if this chat has one (the `queries` are ready to use); otherwise `#fetch` the `pages` it
   lists and follow their links. Never use a blog, forum, Q&A site or another vendor's page.
4. Record the result, one command per gap:
   ```
   python scripts/build_readiness.py lookup --flow-name <name> --gap G… --found "<what the documentation says: operation, object / function, fields, paging, errors>" --source <official URL> [--source references/<file>]
   python scripts/build_readiness.py lookup --flow-name <name> --gap G… --not-found --searched "<queries and pages checked>"
   ```
   Found: the gap is RESOLVED and the plan uses the details, with the source shown. Not found:
   it becomes missing logic (placeholder process, or blocked if most of the integration is
   unknown). The script refuses a source that isn't official documentation.
Only the published interface of a standard application is looked up. The project's own logic
(its custom code, its own subprocesses, its business rules) is never taken from the web.
`APPROVE PLAN` is not possible while a lookup is pending.

Each component is marked BUILDABLE / REVIEW / LOOKUP / BLOCKED, with its unknown-logic share in
the gap report. Also review the parser's classification yourself against the source. If a
finding is misclassified, or a gap the parser missed is visible to you, say so in the analysis
report. Never quietly change a classification. Present the readiness table, the lookups (found,
with sources; not found), every placeholder process with what it stands in for, and every
blocked integration with what the architect must supply. `/migration-plan` lists them in the
plan's considerations; the architect changes them with `MODIFY PLAN`, not through questions.

## Persist the IR
For every analyzed item save its IR to `.migration-staging/<plan-key>/MigrationPlan/source-ir.json` (plan key = `python scripts/output_layout.py plan-key --source-id <id>`: the project short name, or the interface name for a standalone interface; nothing is written under `migration-output/` before `/migrate` Step 0)
(webMethods / Celigo / TIBCO / TDD / microservice: pipe the parser's `--json` output to a file and run
`python scripts/coverage_verifier.py init --flow-name <name> --ir-json <file>`; IIB: call
`python scripts/iib_ir_adapter.py <app-folder> --json > ir.json` and the same `coverage_verifier.py init`). This is the
source baseline `/migration-plan` and `/migrate` verify against.

## Notes
- This command never generates Boomi components — analysis only.
- IIB subflows: recursively analyze and roll the worst score up into the parent flow's
  score (subflow itself still listed separately) — unchanged behavior.
- webMethods: the inventory unit is the **integration** (entry-point flow), not each flow
  service. `webmethods_parser.py` builds a call graph over all flow services and writes the
  result to the IR's `consolidation` block: entry points (flows nothing else in the package
  calls, plus manifest startup services; override with `--entry <service>`), flows inlined
  into each integration, and common flows used by 2+ integrations. List one row per
  integration (columns: **Integration | Source flows folded in | Common subprocesses called |
  Score | Why**) and list the common subprocesses in a separate table (**Common flow | Used
  by**). Never list the 20 callee flows as 20 top-level items. Surface recursive/orphan
  cycles and external (non-package) INVOKEs from `unresolved_questions`.
- TIBCO: like webMethods, the inventory unit is the **integration** (entry process), not each
  process; callee processes are folded into it or listed as common subprocesses. Never list
  20 called processes as 20 top-level items.
- Celigo: a flow's export/imports are analyzed as part of that flow, not listed separately,
  consistent with "Export parser"/"Import parser" being sub-parsers of the Flow parser per
  the mapping doc's Celigo parser table.
